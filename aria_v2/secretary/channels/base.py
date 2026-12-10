class Channel:
    """Minimal interface every channel (desktop, Telegram, voice) implements."""
    name = "base"

    async def say(self, text: str):
        raise NotImplementedError

    async def confirm(self, text: str) -> bool:
        """Show `text` and return True/False. Default: console y/n (used as a last resort)."""
        print("\n[CONFIRM NEEDED]\n" + text)
        try:
            return input("Approve? [y/N] ").strip().lower().startswith("y")
        except EOFError:
            return False
