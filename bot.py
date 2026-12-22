"""Entry point for The House Cup Discord bot."""
import asyncio
import logging
import unicodedata

import discord
from aiohttp import web
from discord.ext import commands

from config import load_config
from storage import Storage, HOUSES

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
log = logging.getLogger("house-cup")


class HouseCupBot(commands.Bot):
    def __init__(self, config):
        intents = discord.Intents.default()
        intents.guilds = True
        intents.members = True
        intents.message_content = True
        super().__init__(command_prefix="!", intents=intents)
        self.config = config
        self.storage = Storage(config.database_path)
        self.health_runner = None

    async def setup_hook(self):
        await self.load_extension("commands")
        if self.config.guild_ids:
            for guild_id in self.config.guild_ids:
                guild = discord.Object(id=guild_id)
                self.tree.copy_global_to(guild=guild)
                await self.tree.sync(guild=guild)
                log.info("Slash commands synced to guild %s", guild_id)
        else:
            await self.tree.sync()
            log.info("Global slash commands synced")

    async def on_ready(self):
        log.info("Logged in as %s (ID: %s)", self.user, self.user.id)
        await self.start_health_server()

    @staticmethod
    def _normalise_role_name(value: str) -> str:
        return " ".join(unicodedata.normalize("NFKC", value).casefold().split())

    async def on_member_update(self, before: discord.Member, after: discord.Member):
        if before.guild.id != after.guild.id:
            return
        canonical = {self._normalise_role_name(house): house for house in HOUSES}
        before_houses = {
            canonical[self._normalise_role_name(role.name)]
            for role in before.roles
            if self._normalise_role_name(role.name) in canonical
        }
        after_houses = {
            canonical[self._normalise_role_name(role.name)]
            for role in after.roles
            if self._normalise_role_name(role.name) in canonical
        }
        if before_houses != after_houses:
            selected = next(iter(after_houses)) if len(after_houses) == 1 else None
            self.storage.set_house(after.guild.id, after.id, selected)

    async def start_health_server(self):
        if self.health_runner is not None:
            return

        async def health(_request):
            return web.json_response({"status": "ok", "bot_ready": self.is_ready()})

        app = web.Application()
        app.router.add_get("/", health)
        app.router.add_get("/health", health)
        self.health_runner = web.AppRunner(app)
        await self.health_runner.setup()
        site = web.TCPSite(
            self.health_runner, self.config.health_host, self.config.health_port
        )
        await site.start()
        log.info("Health server listening on %s:%s",
                 self.config.health_host, self.config.health_port)

    async def close(self):
        if self.health_runner:
            await self.health_runner.cleanup()
        await super().close()


async def main():
    config = load_config()
    bot = HouseCupBot(config)
    async with bot:
        await bot.start(config.discord_token)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
