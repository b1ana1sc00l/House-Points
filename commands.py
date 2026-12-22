"""Discord commands and natural-language point management for The House Cup."""
import asyncio
import logging
import time
import unicodedata
import discord
from discord import app_commands
from discord.ext import commands

from sorting import sort_messages, SortingError
from storage import HOUSES
from points_parser import interpret_point_message, extract_member_aliases

# Sorting scan controls. Excluded IDs are Discord channel/thread IDs, not names.
# Add IDs here to keep specific channels out of every sorting scan.
SORT_EXCLUDED_CHANNEL_IDS: set[int] = {
    1558370388994555955,
    1569874460494921818,
    1575343133367996478,
    1575343272618885150,
    1539879045993336852,
    1579237468975272098,
    1579237652979388507,
    1536262005953134663,
    1573246976139460659,
    1573248735092146237,
}

# Maximum messages inspected across all accessible channels in one /sort run.
SORT_SCAN_MESSAGE_LIMIT = 12000
# Stop collecting once this many messages from the target member have been found.
SORT_TARGET_MESSAGE_LIMIT = 1500
# Keep the AI assessment bounded while sampling across the member's full stored history.
SORT_ANALYSIS_MESSAGE_LIMIT = 500
POINTS_ROLES = {
    "Councillor", "Keeper", "Minister For Magic", "Elder",
    "Wundersmith", "Deputy Headmistress",
}


def normalise(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def house_for(member: discord.Member) -> str | None:
    # Return the canonical house name, not the role's possibly decorative
    # Discord name. Storage only accepts the four canonical house names.
    found = [house for house in HOUSES
             if any(normalise(role.name) == normalise(house) for role in member.roles)]
    return found[0] if len(found) == 1 else None


def can_manage_points(member: discord.Member) -> bool:
    allowed = {normalise(name) for name in POINTS_ROLES}
    return member.guild.owner_id == member.id or any(normalise(role.name) in allowed for role in member.roles)


def balanced_message_sample(messages_by_channel: dict[int, list[tuple[object, str]]],
                            limit: int = SORT_SCAN_MESSAGE_LIMIT) -> list[str]:
    """Choose up to the total limit, distributing selections across channels."""
    channels = [sorted(messages, key=lambda item: item[0])
                for messages in messages_by_channel.values() if messages]
    selected = []
    positions = [0] * len(channels)
    remaining = sum(len(channel) for channel in channels)
    while len(selected) < limit and remaining:
        progressed = False
        for index, channel in enumerate(channels):
            if len(selected) >= limit:
                break
            if positions[index] < len(channel):
                selected.append(channel[positions[index]])
                positions[index] += 1
                remaining -= 1
                progressed = True
        if not progressed:
            break
    selected.sort(key=lambda item: item[0])
    return [content for _, content in selected]


def representative_message_sample(messages: list[str],
                                limit: int = SORT_ANALYSIS_MESSAGE_LIMIT) -> list[str]:
    """Sample evenly across the full chronological history, not just the newest messages."""
    if len(messages) <= limit:
        return messages
    if limit <= 1:
        return [messages[-1]]
    last_index = len(messages) - 1
    indices = [round(i * last_index / (limit - 1)) for i in range(limit)]
    return [messages[index] for index in indices]


class HouseCupCommands(commands.Cog):

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="sort", description="Sort yourself or another server member.")
    @app_commands.describe(member="The member to sort (defaults to you)")
    async def sort_run(self, interaction: discord.Interaction, member: discord.Member | None = None):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return await interaction.response.send_message("Sorting is only available inside a server.", ephemeral=True)
        member = member or interaction.user
        if member.bot:
            return await interaction.response.send_message("I can't sort bot accounts.", ephemeral=True)
        await interaction.response.defer(thinking=True)

        logger = logging.getLogger(__name__)
        sort_started = time.perf_counter()
        stage = "starting"
        try:
                messages_by_channel: dict[int, list[tuple[int, str, str]]] = {}
                stage = "channel and thread discovery"
                discovery_started = time.perf_counter()
                channels = {c.id: c for c in interaction.guild.text_channels}
                channels.update({t.id: t for t in interaction.guild.threads})
                parents = list(interaction.guild.text_channels) + list(getattr(interaction.guild, "forum_channels", []))
                for parent in parents:
                    archived = getattr(parent, "archived_threads", None)
                    if archived is None:
                        continue
                    for private in (False, True):
                        try:
                            async for thread in archived(limit=None, private=private):
                                channels[thread.id] = thread
                        except (discord.Forbidden, discord.HTTPException, TypeError):
                            continue

                logger.info(
                    "SORT TIMING guild=%s member=%s stage=discovery seconds=%.2f channels=%s",
                    interaction.guild.id, member.id, time.perf_counter() - discovery_started, len(channels)
                )
                stage = "Discord message-history scan"
                scan_started = time.perf_counter()
                eligible_channels = []
                for channel in channels.values():
                    permissions = channel.permissions_for(interaction.guild.me)
                    if permissions.view_channel and permissions.read_message_history:
                        eligible_channels.append(channel)

                scanned_channels = 0
                messages_read = 0
                matched_messages = 0
                bot_messages_skipped = 0
                excluded_channels_skipped = 0
                scan_iterators = []
                channel_names = {}
                for channel in eligible_channels:
                    if channel.id in SORT_EXCLUDED_CHANNEL_IDS:
                        excluded_channels_skipped += 1
                        continue
                    scanned_channels += 1
                    channel_names[channel.id] = getattr(channel, "name", "unknown")
                    scan_iterators.append(
                        (channel.id, channel.history(
                            limit=SORT_SCAN_MESSAGE_LIMIT, oldest_first=False
                        ).__aiter__())
                    )

                # Round-robin through channel histories. This avoids giving the
                # first channels all the scan budget and reaches older messages
                # in busy channels when more evidence is needed.
                active_iterators = list(scan_iterators)
                while (active_iterators
                       and messages_read < SORT_SCAN_MESSAGE_LIMIT
                       and matched_messages < SORT_TARGET_MESSAGE_LIMIT):
                    next_round = []
                    for channel_id, iterator in active_iterators:
                        if (messages_read >= SORT_SCAN_MESSAGE_LIMIT
                                or matched_messages >= SORT_TARGET_MESSAGE_LIMIT):
                            break
                        try:
                            message = await iterator.__anext__()
                        except StopAsyncIteration:
                            continue
                        except (discord.Forbidden, discord.HTTPException) as exc:
                            logger.warning(
                                "SORT SCAN channel_error guild=%s channel=%s channel_id=%s error=%s",
                                interaction.guild.id, channel_names[channel_id], channel_id,
                                type(exc).__name__
                            )
                            continue

                        next_round.append((channel_id, iterator))
                        messages_read += 1

                        # Bot accounts and webhook posts are never sorting evidence.
                        if message.author.bot or message.webhook_id is not None:
                            bot_messages_skipped += 1
                            continue

                        if message.author.id == member.id and message.content.strip():
                            messages_by_channel.setdefault(channel_id, []).append(
                                (message.id, message.created_at.isoformat(), message.content.strip())
                            )
                            matched_messages += 1

                    active_iterators = next_round

                scan_seconds = time.perf_counter() - scan_started
                logger.info(
                    "SORT TIMING guild=%s member=%s stage=history_scan seconds=%.2f "
                    "accessible_channels=%s excluded_channels=%s messages_read=%s "
                    "scan_limit=%s target_messages=%s bot_messages_skipped=%s",
                    interaction.guild.id, member.id, scan_seconds, scanned_channels,
                    excluded_channels_skipped, messages_read, SORT_SCAN_MESSAGE_LIMIT,
                    matched_messages, bot_messages_skipped
                )
                stage = "message sampling"
                sampling_started = time.perf_counter()
                newly_found = sum(len(messages) for messages in messages_by_channel.values())
                new_records = [
                    (message_id, channel_id, created_at, content)
                    for channel_id, messages in messages_by_channel.items()
                    for message_id, created_at, content in messages
                ]
                newly_stored = self.bot.storage.store_sorting_messages(
                    interaction.guild.id, member.id, new_records
                )
                source_messages = self.bot.storage.get_sorting_messages(
                    interaction.guild.id, member.id
                )
                total_found = len(source_messages)
                analysis_messages = representative_message_sample(source_messages)
                logger.info(
                    "SORT TIMING guild=%s member=%s stage=sampling seconds=%.3f "
                    "newly_found=%s newly_stored=%s cumulative_stored=%s",
                    interaction.guild.id, member.id, time.perf_counter() - sampling_started,
                    newly_found, newly_stored, total_found
                )
                if not source_messages:
                    return await interaction.followup.send(
                        f"I couldn't find any readable text messages from {member.mention} "
                        f"across {scanned_channels} channel/thread(s). Check my View Channel, "
                        "Read Message History and Message Content Intent permissions.",
                        ephemeral=True,
                    )
                stage = "Groq assessment"
                groq_started = time.perf_counter()
                logger.info(
                    "SORT START guild=%s member=%s stored_messages=%s analysis_messages=%s newly_stored=%s",
                    interaction.guild.id, member.id, len(source_messages), len(analysis_messages), newly_stored
                )
                try:
                    report = await sort_messages(self.bot.config.groq_api_key, member.display_name, analysis_messages)
                except SortingError as exc:
                    logger.exception(
                        "SORT FAILED guild=%s member=%s stage=groq_assessment seconds=%.2f",
                        interaction.guild.id, member.id, time.perf_counter() - groq_started
                    )
                    return await interaction.followup.send(str(exc), ephemeral=True)
                logger.info(
                    "SORT TIMING guild=%s member=%s stage=groq_assessment seconds=%.2f",
                    interaction.guild.id, member.id, time.perf_counter() - groq_started
                )

                stage = "house role assignment"
                assignment_started = time.perf_counter()
                house = report["house"]
                # Match house roles by their normalised names so decorative Unicode
                # fonts and capitalisation do not affect role lookup.
                matching_roles = [
                    candidate for candidate in interaction.guild.roles
                    if normalise(candidate.name) == normalise(house)
                ]
                if not matching_roles:
                    return await interaction.followup.send(
                        f"I calculated **{house}**, but couldn't find a matching house role.", ephemeral=True)
                if len(matching_roles) > 1:
                    return await interaction.followup.send(
                        f"I calculated **{house}**, but found more than one role with that name after font normalisation. "
                        "Please make the house role names unique.", ephemeral=True)
                role = matching_roles[0]
                bot_member = interaction.guild.me
                if not bot_member.guild_permissions.manage_roles or role >= bot_member.top_role:
                    return await interaction.followup.send(
                        "I can't assign house roles. Give me Manage Roles and move my bot role above the house roles.",
                        ephemeral=True)
                try:
                    remove_roles = [
                        r for r in member.roles
                        if normalise(r.name) in {normalise(h) for h in HOUSES} and r != role
                    ]
                    if role not in member.roles:
                        await member.add_roles(role, reason="The House Cup sorting")
                    if remove_roles:
                        await member.remove_roles(*remove_roles, reason="The House Cup sorting")
                    self.bot.storage.save_report(interaction.guild.id, member.id, house, report)
                except (discord.Forbidden, discord.HTTPException):
                    return await interaction.followup.send("I couldn't update the member's house roles. Check my role permissions.", ephemeral=True)

                scores = "\n".join(f"**{name}:** {score}/100" for name, score in report["house_scores"].items())
                logger.info(
                    "SORT TIMING guild=%s member=%s stage=role_assignment seconds=%.2f total_seconds=%.2f",
                    interaction.guild.id, member.id, time.perf_counter() - assignment_started,
                    time.perf_counter() - sort_started
                )
                report["message_stats"] = {
                    "messages_checked": messages_read,
                    "bot_messages_skipped": bot_messages_skipped,
                    "excluded_channels_skipped": excluded_channels_skipped,
                    "new_messages": newly_stored,
                    "old_messages": max(0, len(source_messages) - newly_stored),
                    "stored_messages": len(source_messages),
                    "total_messages_analysed": len(analysis_messages),
                    "sorting_duration": round(time.perf_counter() - sort_started, 2),
                    "channels_checked": scanned_channels,
                }
                from datetime import datetime
                report["sorted_at"] = datetime.now().astimezone().strftime("%d/%m/%Y %H:%M %Z")
                self.bot.storage.save_report(interaction.guild.id, member.id, house, report)
                emoji = {"Gryffindor": "🦁", "Hufflepuff": "🦡", "Ravenclaw": "🦅", "Slytherin": "🐍"}[house]
                await interaction.followup.send(
                    f"🎩 **The Sorting Hat**\n{member.mention} has been sorted into **{house}**! {emoji}"
                )
        except Exception:
            logger.exception(
                "SORT FAILED guild=%s member=%s elapsed_seconds=%.2f stage=%s",
                interaction.guild.id, member.id, time.perf_counter() - sort_started, stage
            )
            await interaction.followup.send(
                "The sorting process encountered an unexpected error. Please try again later.",
                ephemeral=True,
            )

    @app_commands.command(name="houseinfo", description="View house members and house points.")
    async def house_info(self, interaction: discord.Interaction):
        if not interaction.guild:
            return await interaction.response.send_message("Use this in a server.", ephemeral=True)
        point_totals = dict(self.bot.storage.house_leaderboard(interaction.guild.id))
        colours = {"Gryffindor": discord.Colour.red(), "Hufflepuff": discord.Colour.gold(),
                   "Ravenclaw": discord.Colour.blue(), "Slytherin": discord.Colour.green()}
        emojis = {"Gryffindor": "🦁", "Hufflepuff": "🦡", "Ravenclaw": "🦅", "Slytherin": "🐍"}
        embeds = []
        for house in HOUSES:
            members = [m for m in interaction.guild.members if not m.bot and
                       any(normalise(r.name) == normalise(house) for r in m.roles)]
            members.sort(key=lambda item: item.display_name.casefold())
            member_text = "\n".join(f"• {m.display_name}" for m in members) or "No members currently assigned."
            description = (f"**Users in house:** {len(members)}\n"
                           f"**House points:** {point_totals.get(house, 0)}\n\n"
                           f"**Members:**\n{member_text}")
            embeds.append(discord.Embed(title=f"{emojis[house]} {house}",
                                        description=description[:4000], colour=colours[house]))
        await interaction.response.send_message(embeds=embeds)

    @app_commands.command(name="sortinfo", description="View a member's complete Sorting Hat analysis.")
    @app_commands.describe(member="The member whose sorting analysis you want to view")
    async def sort_info(self, interaction: discord.Interaction, member: discord.Member):
        if not interaction.guild:
            return await interaction.response.send_message("Use this in a server.", ephemeral=True)
        report = self.bot.storage.get_report(interaction.guild.id, member.id)
        if not report:
            return await interaction.response.send_message(
                f"{member.mention} does not have a saved sorting report yet.", ephemeral=True)
        stats = report.get("message_stats", {})
        ranking = sorted(report["house_scores"].items(), key=lambda item: item[1], reverse=True)
        overview = [f"**Member:** {member.mention}", f"**Assigned house:** {report['house']}",
                    "", "🏆 **House ranking**"]
        for index, (name, score) in enumerate(ranking, 1):
            gap = ranking[0][1] - score
            suffix = " · Highest score" if index == 1 else f" · {gap} points behind first"
            overview.append(f"{index}. **{name} — {score:.1f}/100**{suffix}")
        overview.extend(["", "📊 **Message statistics**",
            f"**Total messages analysed:** {stats.get('total_messages_analysed', 'Not recorded')}",
            f"**New messages:** {stats.get('new_messages', 'Not recorded')}",
            f"**Old messages:** {stats.get('old_messages', 'Not recorded')}",
            f"**Total messages stored:** {stats.get('stored_messages', 'Not recorded')}",
            f"**Bot/webhook messages skipped:** {stats.get('bot_messages_skipped', 'Not recorded')}",
            f"**Excluded channels skipped:** {stats.get('excluded_channels_skipped', 'Not recorded')}",
            f"**Sorting duration:** {stats.get('sorting_duration', 'Not recorded')} seconds"])
        if report.get("sorted_at"):
            overview.append(f"**Sorted at:** {report['sorted_at']}")
        if report.get("summary"):
            overview.extend(["", f"**Summary:** {report['summary']}"])
        await interaction.response.send_message(embed=discord.Embed(
            title="🎩 The Sorting Hat — Complete Analysis",
            description="\n".join(overview)[:4000], colour=discord.Colour.green()))

        house_traits = {
            "Gryffindor": ("courage", "nerve", "determination"),
            "Hufflepuff": ("loyalty", "fairness", "patience"),
            "Ravenclaw": ("curiosity", "wit", "creativity"),
            "Slytherin": ("ambition", "resourcefulness", "strategic_thinking"),
        }
        trait_meanings = {
            "courage": "Bravery, facing challenges, and standing up for what is right.",
            "nerve": "Confidence, boldness, and willingness to take risks or speak up.",
            "determination": "Persistence, resolve, and continuing towards a goal.",
            "loyalty": "Faithfulness, dependability, and standing by others.",
            "fairness": "Honesty, justice, equal treatment, and consideration of others.",
            "patience": "Calmness, tolerance, and the ability to wait or persevere.",
            "curiosity": "Interest in learning, exploring ideas, asking questions, or understanding how things work.",
            "wit": "Quick thinking, cleverness, humour, and sharp understanding.",
            "creativity": "Original thinking, imagination, inventiveness, or finding unusual approaches.",
            "ambition": "Drive, aspiration, and determination to achieve something.",
            "resourcefulness": "Finding practical solutions and making effective use of available resources.",
            "strategic_thinking": "Planning ahead, recognising patterns, and choosing thoughtful approaches.",
        }
        colours = {"Gryffindor": discord.Colour.red(), "Hufflepuff": discord.Colour.gold(),
                   "Ravenclaw": discord.Colour.blue(), "Slytherin": discord.Colour.green()}
        emojis = {"Gryffindor": "🦁", "Hufflepuff": "🦡", "Ravenclaw": "🦅", "Slytherin": "🐍"}
        for house, traits in house_traits.items():
            parts = [f"**House score:** {report['house_scores'][house]:.1f}/100",
                     "Each trait below includes its score, explanation, trait meaning when available, and evidence excerpts.", ""]
            for trait in traits:
                detail = report["traits"][trait]
                parts.extend([f"**{trait.replace('_', ' ').title()} — {detail['score']:.1f}/100**",
                              f"**Score:** {detail['score']:.1f}/100", "",
                              f"**Explanation:** {detail.get('explanation') or 'No explanation available.'}", "",
                              f"**Trait meaning:** {trait_meanings[trait]}", "",
                              "**Evidence patterns:**"])
                evidence_summary = detail.get("evidence_summary", "")
                if evidence_summary:
                    parts.append(evidence_summary)
                else:
                    parts.append("No clear recurring pattern was identified for this trait.")
                parts.append("")
            await interaction.followup.send(embed=discord.Embed(
                title=f"{emojis[house]} {house} — Trait Analysis",
                description="\n".join(parts)[:4000], colour=colours[house]))

    async def _apply_points(self, guild: discord.Guild, actor: discord.Member, action: str,
                            amount: int, target_member: discord.Member | None,
                            target_house: str | None, reason: str = ""):
        reason = reason.strip()[:300]
        reason_text = f"\n**Reason:** {reason}" if reason else ""
        if target_member is not None:
            member_house = house_for(target_member)
            if member_house is None:
                return "That member needs exactly one recognised house role before receiving or losing member points."
            signed = amount if action == "add" else -amount
            self.bot.storage.record_member_points(guild.id, actor.id, target_member.id,
                                                  member_house, signed, reason, action)
            return (f"{amount} point(s) {'awarded to' if action == 'add' else 'deducted from'} "
                    f"{target_member.mention}. {member_house} also {'gains' if action == 'add' else 'loses'} "
                    f"{amount} house point(s).{reason_text}")
        signed = amount if action == "add" else -amount
        self.bot.storage.record_house_points(guild.id, actor.id, target_house, signed, reason, action)
        return (f"{target_house} {'gains' if action == 'add' else 'loses'} {amount} house point(s). "
                f"No member's personal total changed.{reason_text}")

    async def _legacy_points_command(self, interaction: discord.Interaction, action: str,
                                     amount: int, member: discord.Member | None,
                                     house: str | None, reason: str):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return await interaction.response.send_message("Use this in a server.", ephemeral=True)
        if not can_manage_points(interaction.user):
            return await interaction.response.send_message("You need an authorised House Cup staff role to change points.", ephemeral=True)
        if (member is None) == (house is None):
            return await interaction.response.send_message("Choose exactly one target: a member or a house.", ephemeral=True)
        result = await self._apply_points(interaction.guild, interaction.user, action, amount,
                                          member, house, reason.strip()[:300])
        await interaction.response.send_message(result)

    @app_commands.command(name="addpoints", description="Award points to a member or house.")
    @app_commands.choices(house=[app_commands.Choice(name=h, value=h) for h in HOUSES])
    @app_commands.describe(amount="Number of points to award", member="Member to award (also adds to their house)",
                           house="House to award", reason="Optional explanation")
    async def add_points_legacy(self, interaction: discord.Interaction,
                                amount: app_commands.Range[int, 1, 10000],
                                member: discord.Member | None = None,
                                house: str | None = None, reason: str = ""):
        await self._legacy_points_command(interaction, "add", amount, member, house, reason)

    @app_commands.command(name="removepoints", description="Deduct points from a member or house.")
    @app_commands.choices(house=[app_commands.Choice(name=h, value=h) for h in HOUSES])
    @app_commands.describe(amount="Number of points to deduct", member="Member to deduct from (also subtracts from their house)",
                           house="House to deduct from", reason="Optional explanation")
    async def remove_points_legacy(self, interaction: discord.Interaction,
                                   amount: app_commands.Range[int, 1, 10000],
                                   member: discord.Member | None = None,
                                   house: str | None = None, reason: str = ""):
        await self._legacy_points_command(interaction, "remove", amount, member, house, reason)

    @app_commands.command(name="leaderboard", description="View the house, user, or combined points leaderboard.")
    @app_commands.choices(view=[
        app_commands.Choice(name="House", value="house"),
        app_commands.Choice(name="User", value="user"),
        app_commands.Choice(name="Both", value="both"),
    ])
    @app_commands.describe(view="Choose which leaderboard to show (defaults to House)")
    async def leaderboard(self, interaction: discord.Interaction, view: str | None = None):
        if not interaction.guild:
            return await interaction.response.send_message("Use this in a server.")
        view = view or "house"
        embeds = []
        if view in ("house", "both"):
            rows = self.bot.storage.house_leaderboard(interaction.guild.id)
            house_emojis = {"Gryffindor": "🦁", "Hufflepuff": "🦡",
                            "Ravenclaw": "🦅", "Slytherin": "🐍"}
            rank_emojis = ("🥇", "🥈", "🥉", "🏅")
            lines = [
                f"{rank_emojis[i - 1]} **{name}** — **{points}** point{'s' if abs(points) != 1 else ''} "
                f"{house_emojis.get(name, '')}"
                for i, (name, points) in enumerate(rows, 1)
            ]
            embeds.append(discord.Embed(title="🏆 House leaderboard", description="\n".join(lines),
                                        colour=discord.Colour.blurple()))
        if view in ("user", "both"):
            rows = self.bot.storage.user_leaderboard(interaction.guild.id)
            lines = []
            for i, row in enumerate(rows, 1):
                member = interaction.guild.get_member(row["user_id"])
                name = member.display_name if member else f"Former member ({row['user_id']})"
                lines.append(f"**{i}. {name}** ({row['house'] or 'Unsorted'}) — {row['member_points']} points")
            embeds.append(discord.Embed(title="🏅 User leaderboard",
                                        description="\n".join(lines) if lines else "No member points have been recorded yet.",
                                        colour=discord.Colour.blurple()))
        await interaction.response.send_message(embeds=embeds)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if not message.guild or message.author.bot or not isinstance(message.author, discord.Member):
            return
        if message.content.startswith(("!", "/", ".")):
            return
        members = [m for m in message.guild.members if not m.bot]
        roster = [{"id": m.id, "display_name": m.display_name, "username": m.name,
                   "normalised_display_name": normalise(m.display_name),
                   "normalised_username": normalise(m.name),
                   "aliases": self.bot.storage.get_member_aliases(message.guild.id, m.id)}
                  for m in members]

        # Alias learning is available to everyone; point changes remain staff-only.
        lower_content = message.content.casefold()
        alias_cues = (" is ", " aka ", "also known as", "goes by", "call him",
                      "call her", "call them", "we call", "nickname", "nicknamed")
        if any(cue in lower_content for cue in alias_cues):
            alias_data = await extract_member_aliases(
                self.bot.config.groq_api_key, message.content, roster
            )
            if alias_data:
                target_id = alias_data["user_id"]
                saved = 0
                for alias in alias_data["aliases"]:
                    name_matches = [m for m in members if normalise(alias) in
                                    {normalise(m.display_name), normalise(m.name)}]
                    if name_matches and any(m.id != target_id for m in name_matches):
                        continue
                    if self.bot.storage.add_member_alias(message.guild.id, target_id, alias):
                        saved += 1
                if saved:
                    logging.getLogger(__name__).info(
                        "Learned %s aliases for guild=%s member=%s",
                        saved, message.guild.id, target_id
                    )

        if not can_manage_points(message.author):
            return
        parsed = await interpret_point_message(self.bot.config.groq_api_key, message.content,
                                               roster, [m.id for m in message.mentions])
        if not parsed:
            return
        target_member = None
        target_house = None
        if parsed["target_type"] == "house":
            matches = [h for h in HOUSES if normalise(h) == normalise(parsed["target"])]
            if len(matches) != 1:
                return
            target_house = matches[0]
        else:
            mention_ids = {m.id for m in message.mentions}
            if len(mention_ids) == 1:
                target_member = message.guild.get_member(next(iter(mention_ids)))
            else:
                needle = normalise(parsed["target"])
                alias_ids = self.bot.storage.find_alias_user_ids(message.guild.id, parsed["target"])
                matches = [m for m in members if m.id in alias_ids]
                if not matches:
                    matches = [m for m in members if needle in
                               {normalise(m.display_name), normalise(m.name)}]
                if not matches:
                    matches = [m for m in members if needle in normalise(m.display_name)
                               or needle in normalise(m.name)]
                if len(matches) != 1:
                    await message.reply("I couldn't confidently identify that member. Please clarify their name or mention them.", mention_author=False)
                    return
                target_member = matches[0]
        if target_member is None and target_house is None:
            return
        if not self.bot.storage.claim_point_message(message.guild.id, message.id):
            return
        try:
            result = await self._apply_points(message.guild, message.author, parsed["action"],
                                              parsed["amount"], target_member, target_house,
                                              parsed["reason"])
        except Exception:
            logging.getLogger(__name__).exception(
                "Natural-language point update failed: guild=%s actor=%s target_user=%s "
                "target_house=%s action=%s amount=%s",
                message.guild.id, message.author.id,
                target_member.id if target_member else None,
                target_house, parsed["action"], parsed["amount"],
            )
            await message.reply("I couldn't complete that points change. No confirmation was issued; please check the points before retrying.", mention_author=False)
            return
        await message.reply(result, mention_author=False)


async def setup(bot: commands.Bot):
    await bot.add_cog(HouseCupCommands(bot))
