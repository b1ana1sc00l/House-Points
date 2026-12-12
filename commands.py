"""Discord slash commands for The House Cup."""
import discord
from discord import app_commands
from discord.ext import commands

from sorting import sort_messages, SortingError
from storage import HOUSES

HOUSE_ROLES = set(HOUSES)
POINTS_ROLES = {
    "𝑪𝒐𝒖𝒏𝒄𝒊𝒍𝒍𝒐𝒓",
    "𝑲𝒆𝒆𝒑𝒆𝒓",
    "𝑴𝒊𝒏𝒊𝒔𝒕𝒆𝒓 𝑭𝒐𝒓 𝑴𝒂𝒈𝒊𝒄",
    "𝑬𝒍𝒅𝒆𝒓",
    "𝑾𝒖𝒏𝒅𝒆𝒓𝒔𝒎𝒊𝒕𝒉",
    "𝑫𝒆𝒑𝒖𝒕𝒚 𝑯𝒆𝒂𝒅𝒎𝒊𝒔𝒕𝒓𝒆𝒔𝒔",
}


def house_for(member: discord.Member) -> str | None:
    found = [role.name for role in member.roles if role.name in HOUSE_ROLES]
    return found[0] if len(found) == 1 else None


def can_manage_points(member: discord.Member) -> bool:
    return member.guild.owner_id == member.id or any(
        role.name in POINTS_ROLES for role in member.roles
    )


class HouseCupCommands(commands.Cog):
    house = app_commands.Group(name="house", description="House-related commands")
    user = app_commands.Group(name="user", description="Member-related commands")

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="sort", description="Discover which Hogwarts house suits you.")
    @app_commands.describe(member="The server member to sort (defaults to you)")
    async def sort_member(
        self, interaction: discord.Interaction, member: discord.Member | None = None
    ):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return await interaction.response.send_message(
                "Sorting is only available inside a server.", ephemeral=True
            )
        member = member or interaction.user
        if member.bot:
            return await interaction.response.send_message(
                "I can't sort bot accounts.", ephemeral=True
            )
        await interaction.response.defer(ephemeral=True, thinking=True)

        collected = []
        # Include regular text channels, active threads, and archived threads
        # the bot is permitted to access.
        channels_to_scan = {channel.id: channel for channel in interaction.guild.text_channels}
        channels_to_scan.update({thread.id: thread for thread in interaction.guild.threads})

        archive_parents = list(interaction.guild.text_channels)
        archive_parents.extend(getattr(interaction.guild, "forum_channels", []))
        for parent in archive_parents:
            archived_threads = getattr(parent, "archived_threads", None)
            if archived_threads is None:
                continue
            for private in (False, True):
                try:
                    async for thread in archived_threads(limit=None, private=private):
                        channels_to_scan[thread.id] = thread
                except (discord.Forbidden, discord.HTTPException, TypeError):
                    continue

        for channel in channels_to_scan.values():
            permissions = channel.permissions_for(interaction.guild.me)
            if not (permissions.view_channel and permissions.read_message_history):
                continue
            try:
                # Fetch the full message history available to the bot in this channel/thread.
                async for message in channel.history(limit=None, oldest_first=True):
                    if message.author.id == member.id and message.content.strip():
                        collected.append((message.created_at, message.content.strip()))
            except (discord.Forbidden, discord.HTTPException):
                continue

        collected.sort(key=lambda item: item[0])
        # Pass every collected message to the sorting pipeline; it batches long histories.
        source_messages = [content for _, content in collected]
        try:
            report = await sort_messages(
                self.bot.config.groq_api_key, member.display_name, source_messages
            )
        except SortingError as exc:
            return await interaction.followup.send(str(exc), ephemeral=True)

        house = report["house"]
        role = discord.utils.get(interaction.guild.roles, name=house)
        if role is None:
            return await interaction.followup.send(
                f"I calculated **{house}**, but I couldn't find a role named {house}. "
                "Ask a server administrator to create the four house roles.",
                ephemeral=True,
            )
        bot_member = interaction.guild.me
        if not bot_member.guild_permissions.manage_roles or role >= bot_member.top_role:
            return await interaction.followup.send(
                "I can't assign house roles. Please give me Manage Roles and move my "
                "bot role above the house roles.", ephemeral=True
            )

        try:
            remove_roles = [r for r in member.roles if r.name in HOUSE_ROLES and r != role]
            if role not in member.roles:
                await member.add_roles(role, reason="The House Cup sorting")
            if remove_roles:
                await member.remove_roles(*remove_roles, reason="The House Cup sorting")
            self.bot.storage.save_report(interaction.guild.id, member.id, house, report)
        except (discord.Forbidden, discord.HTTPException):
            return await interaction.followup.send(
                "I couldn't update your house roles. Check my Manage Roles permission "
                "and role position, then try again.", ephemeral=True
            )

        scores = "\n".join(
            f"**{name}:** {score}/100" for name, score in report["house_scores"].items()
        )
        await interaction.followup.send(
            f"## The Sorting Hat has spoken: {house}!\n"
            f"**Sorted member:** {member.mention}\n\n"
            f"{report['summary']}\n\n{scores}\n\n"
            "_This is a fun fictional sorting, not a scientific personality assessment. "
            "I only considered messages in channels I can read._",
            ephemeral=True,
        )

    @app_commands.command(name="sortinfo", description="View your saved sorting report.")
    async def sort_info(self, interaction: discord.Interaction):
        if not interaction.guild:
            return await interaction.response.send_message("Use this in a server.", ephemeral=True)
        report = self.bot.storage.get_report(interaction.guild.id, interaction.user.id)
        if not report:
            return await interaction.response.send_message(
                "You don't have a saved sorting yet. Try /sort!", ephemeral=True
            )
        trait_lines = []
        for trait, details in report["traits"].items():
            evidence = f" — “{details['evidence']}”" if details["evidence"] else ""
            trait_lines.append(f"**{trait.replace('_', ' ').title()}:** {details['score']}/100{evidence}")
        embed = discord.Embed(
            title=f"Your Sorting Report — {report['house']}",
            description="\n".join(trait_lines)[:4000],
            colour=discord.Colour.blurple(),
        )
        embed.set_footer(text="For fun only • Evidence quotes are checked against accessible messages")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="houseinfo", description="View a house's points and members.")
    @app_commands.describe(house="The Hogwarts house to view")
    @app_commands.choices(house=[app_commands.Choice(name=h, value=h) for h in HOUSES])
    async def house_info(self, interaction: discord.Interaction, house: str):
        if not interaction.guild:
            return await interaction.response.send_message("Use this in a server.", ephemeral=True)
        points = self.bot.storage.get_house_points(interaction.guild.id, house)
        members = [
            member.mention for member in interaction.guild.members
            if any(role.name == house for role in member.roles)
        ]
        description = "\n".join(members[:30]) if members else "No members assigned yet."
        embed = discord.Embed(title=house, description=description,
                              colour=discord.Colour.blurple())
        embed.add_field(name="House points", value=str(points), inline=False)
        await interaction.response.send_message(embed=embed)

    async def _change_points(
        self, interaction: discord.Interaction, amount: int, reason: str,
        member: discord.Member | None, house: str | None, entry_type: str,
    ):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return await interaction.response.send_message("Use this in a server.", ephemeral=True)
        if not can_manage_points(interaction.user):
            return await interaction.response.send_message(
                "You need an authorised House Cup staff role to change points.",
                ephemeral=True,
            )
        if (member is None) == (house is None):
            return await interaction.response.send_message(
                "Choose either a member or a house, not both.", ephemeral=True
            )
        if amount <= 0 or amount > 10000:
            return await interaction.response.send_message(
                "Enter a number from 1 to 10,000.", ephemeral=True
            )
        if not reason.strip():
            return await interaction.response.send_message("Please include a reason.", ephemeral=True)
        if len(reason.strip()) > 300:
            return await interaction.response.send_message("Keep the reason to 300 characters or fewer.", ephemeral=True)

        signed = amount if entry_type == "award" else -amount
        if member is not None:
            member_house = house_for(member)
            if member_house is None:
                return await interaction.response.send_message(
                    "That member needs exactly one recognised house role before receiving "
                    "or losing member points.", ephemeral=True
                )
            self.bot.storage.record_member_points(
                interaction.guild.id, interaction.user.id, member.id,
                member_house, signed, reason.strip(), entry_type,
            )
            message = (
                f"{amount} point(s) {'awarded to' if signed > 0 else 'deducted from'} "
                f"{member.mention}. {member_house} also {'gains' if signed > 0 else 'loses'} "
                f"{amount} house point(s)."
            )
        else:
            self.bot.storage.record_house_points(
                interaction.guild.id, interaction.user.id, house, signed,
                reason.strip(), entry_type,
            )
            message = (
                f"{house} {'gains' if signed > 0 else 'loses'} "
                f"{amount} house point(s). No member's personal total changed."
            )
        await interaction.response.send_message(message)

    @app_commands.command(name="addpoints", description="Award points to a member or directly to a house.")
    @app_commands.describe(amount="Number of points", reason="Why the points are changing",
                           member="Award member points (also adds to their house)",
                           house="Award house points only")
    @app_commands.choices(house=[app_commands.Choice(name=h, value=h) for h in HOUSES])
    async def add_points(
        self, interaction: discord.Interaction, amount: app_commands.Range[int, 1, 10000],
        reason: str,
        member: discord.Member | None = None, house: str | None = None,
    ):
        await self._change_points(interaction, amount, reason, member, house, "award")

    @app_commands.command(name="removepoints", description="Deduct points from a member or directly from a house.")
    @app_commands.describe(amount="Number of points", reason="Why the points are changing",
                           member="Deduct member points (also deducts from their house)",
                           house="Deduct house points only")
    @app_commands.choices(house=[app_commands.Choice(name=h, value=h) for h in HOUSES])
    async def remove_points(
        self, interaction: discord.Interaction, amount: app_commands.Range[int, 1, 10000],
        reason: str,
        member: discord.Member | None = None, house: str | None = None,
    ):
        await self._change_points(interaction, amount, reason, member, house, "deduction")

    @app_commands.command(name="leaderboard", description="View the house or member points leaderboard.")
    @app_commands.describe(board="Which leaderboard to display")
    @app_commands.choices(board=[
        app_commands.Choice(name="House leaderboard", value="house"),
        app_commands.Choice(name="Member leaderboard", value="user"),
    ])
    async def leaderboard(self, interaction: discord.Interaction, board: str):
        if not interaction.guild:
            return await interaction.response.send_message("Use this in a server.", ephemeral=True)
        if board == "house":
            rows = self.bot.storage.house_leaderboard(interaction.guild.id)
            lines = [f"**{i}. {house}** — {points} points"
                     for i, (house, points) in enumerate(rows, 1)]
            title = "House leaderboard"
        else:
            rows = self.bot.storage.user_leaderboard(interaction.guild.id)
            lines = []
            for i, row in enumerate(rows, 1):
                member = interaction.guild.get_member(row["user_id"])
                name = member.display_name if member else f"Former member ({row['user_id']})"
                house_name = row["house"] or "Unsorted"
                lines.append(f"**{i}. {name}** ({house_name}) — {row['member_points']} points")
            if not lines:
                lines = ["No member points have been recorded yet."]
            title = "Member leaderboard"
        embed = discord.Embed(title=title, description="\n".join(lines),
                              colour=discord.Colour.blurple())
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(HouseCupCommands(bot))
