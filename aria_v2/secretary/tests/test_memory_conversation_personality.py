from . import _env  # noqa: F401
import asyncio
import unittest

import conversation
import memory
import personality
import settings


class TestMemory(unittest.TestCase):
    def test_add_search_stemming_categories(self):
        rid = memory.add("I prefer window seats on flights", "preference")
        hits = memory.search("which flight seat do I like")          # 'flight'/'seat' vs 'flights'/'seats'
        self.assertIn(rid, [h["id"] for h in hits])
        self.assertEqual(memory.get(rid)["category"], "preference")
        with self.assertRaises(ValueError):
            memory.add("x", "nonsense-category")
        with self.assertRaises(ValueError):
            memory.add("y" * 600)

    def test_duplicate_and_similar_detection(self):
        memory.add("My university course is Computer Science", "profile")
        self.assertEqual(memory.check("User's university course is Computer Science")[0], "duplicate")
        self.assertEqual(memory.check("I am studying Computer Science at university on my course")[0] in ("similar", "duplicate"), True)
        self.assertEqual(memory.check("The cat needs feeding at six")[0], "new")

    def test_update_and_forget(self):
        rid = memory.add("Gym on Tuesdays", "routine")
        self.assertTrue(memory.update(rid, "Gym on Thursdays"))
        self.assertEqual(memory.get(rid)["text"], "Gym on Thursdays")
        self.assertEqual(memory.search("Thursdays gym")[0]["id"], rid)
        self.assertEqual(memory.search("Tuesdays"), [])               # FTS index was updated, old text gone
        self.assertTrue(memory.remove(rid))
        self.assertIsNone(memory.get(rid))
        self.assertEqual(memory.search("Thursdays gym"), [])
        self.assertFalse(memory.remove(rid))


class TestMemoryTools(unittest.TestCase):
    def run_tool(self, name, args, approve=True):
        import tools.memory_tools  # noqa: F401
        from permissions import Context, Gate, Audit
        from channels.base import Channel

        class Chan(Channel):
            name = "t"
            prompts = []

            async def say(self, t):
                pass

            async def confirm(self, t):
                Chan.prompts.append(t)
                return approve
        Chan.prompts = []
        out = asyncio.run(Gate(Audit()).execute(name, args, Context(Chan(), Audit())))
        return out, Chan.prompts

    def test_remember_flow(self):
        out, prompts = self.run_tool("remember", {"fact": "Allergic to shellfish", "category": "profile"})
        self.assertIn("Saved as memory", out)
        self.assertEqual(len(prompts), 1)                              # asked permission
        out, prompts = self.run_tool("remember", {"fact": "User is allergic to shellfish", "category": "profile"})
        self.assertIn("Already remembered", out)
        self.assertEqual(prompts, [])                                  # duplicate: no pointless prompt
        out, _ = self.run_tool("remember", {"fact": "Allergic to dust", "category": "profile"}, approve=False)
        self.assertIn("DECLINED", out)
        self.assertEqual(memory.search("dust allergy"), [])            # declined means not saved
        settings.set_value("memory.ask_before_saving", "off")
        out, prompts = self.run_tool("remember", {"fact": "Likes jazz while coding", "category": "preference"})
        self.assertIn("Saved", out)
        self.assertEqual(prompts, [])
        settings.reset("memory.ask_before_saving")

    def test_forget_needs_confirmation(self):
        rid = memory.add("Temporary fact to forget", "other")
        out, prompts = self.run_tool("forget", {"memory_id": rid}, approve=False)
        self.assertIn("DECLINED", out)
        self.assertIsNotNone(memory.get(rid))
        self.assertIn("Temporary fact", prompts[0])                    # shows exactly what will be forgotten
        out, _ = self.run_tool("forget", {"memory_id": rid}, approve=True)
        self.assertIsNone(memory.get(rid))


class TestConversation(unittest.TestCase):
    def test_save_search_incognito(self):
        conversation.add("cli", "user", "I need to finish my databases coursework")
        conversation.add("cli", "assistant", "Sounds good, when is it due?")
        self.assertEqual(len(conversation.recent(6)) >= 2, True)
        self.assertTrue(conversation.search("coursework"))
        settings.set_value("conversation.save", "off")
        conversation.add("cli", "user", "secretword_incognito_zebra")
        self.assertEqual(conversation.search("secretword_incognito_zebra"), [])       # not saved to disk
        self.assertTrue(any("zebra" in m["content"] for m in conversation.recent(6)))  # but kept for this session
        settings.reset("conversation.save")


class TestPersonality(unittest.TestCase):
    def test_modes(self):
        self.assertIn("venting", personality.detect_modes("ugh I'm so stressed about this"))
        self.assertIn("technical", personality.detect_modes("I get a traceback when I run my python script"))
        self.assertIn("joking", personality.detect_modes("lol that was hilarious"))
        self.assertEqual(personality.detect_modes("what's up"), ["casual"])
        hint = personality.mode_hint("ugh this bug is driving me mad")
        self.assertIn("venting", hint.lower())
        self.assertIn("Do NOT jump to advice", hint)

    def test_personality_file_and_presets(self):
        text = personality.load()
        self.assertIn("Aria", text)
        self.assertTrue(personality.PATH.exists())
        settings.set_value("personality.preset", "concise")
        self.assertIn("extra brief", personality.load())
        settings.reset("personality.preset")

    def test_voice_replies_are_told_to_be_short(self):
        self.assertIn("SPOKEN", personality.channel_hint("voice"))
        self.assertEqual(personality.channel_hint("telegram"), "")


if __name__ == "__main__":
    unittest.main()
