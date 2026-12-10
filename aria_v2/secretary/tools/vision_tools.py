import asyncio
from pathlib import Path

import settings
import vision
from registry import tool, LOGGED
from tools.files import _safe


@tool("vision", LOGGED, private=True, untrusted=True,
      desc="Take ONE photo with the webcam and answer a question about it, analysed on this computer. "
           "Off by default; asks the user every time; nothing is saved.",
      params={"question": "What to look for, e.g. 'what is this object?' or 'how organised is my desk?'"})
async def look_through_camera(question: str = "", ctx=None):
    if not settings.get("camera.enabled"):
        return "The camera is turned off in settings. The user can enable it with: change_setting camera.enabled on."
    if not await ctx.confirm(f"Use the webcam to take ONE photo now?\nQuestion: {question or 'Describe what you see.'}\n"
                             f"It is analysed on this computer by '{settings.get('vision.model')}' and is not saved.", private=True):
        return "USER DECLINED. Do not take a photo."
    await ctx.say("\U0001F4F7 Camera on \u2014 taking one photo...")
    try:
        img = await asyncio.to_thread(vision.capture_camera, settings.get("camera.index"))
    except Exception as e:
        return f"ERROR: {e}"
    finally:
        await ctx.say("\U0001F4F7 Camera off.")
    try:
        return await asyncio.to_thread(vision.analyze, img, question)
    except Exception as e:
        return f"ERROR: {e}"


@tool("vision", LOGGED, private=True, untrusted=True,
      desc="Take a screenshot and answer a question about it, analysed on this computer. Off by default; asks every time; not saved.",
      params={"question": "What to look at or explain (an error message, a layout...)"})
async def look_at_screen(question: str = "", ctx=None):
    if not settings.get("screen.enabled"):
        return "Screen analysis is turned off in settings. The user can enable it with: change_setting screen.enabled on."
    if not await ctx.confirm(f"Take a screenshot of your screen now and analyse it locally?\nQuestion: {question or 'Describe the screen.'}\n"
                             "Anything visible on screen (including private info) will be seen by the local model. Not saved.", private=True):
        return "USER DECLINED. Do not take a screenshot."
    try:
        img = await asyncio.to_thread(vision.capture_screen)
        return await asyncio.to_thread(vision.analyze, img, question)
    except Exception as e:
        return f"ERROR: {e}"


@tool("vision", LOGGED, private=True, untrusted=True,
      desc="Describe or answer a question about an image file in the allowed folders (e.g. a screenshot the user saved).",
      params={"path": "Image file path", "question": "What to look for"})
async def describe_image_file(path: str, question: str = ""):
    p = _safe(path)
    if p.suffix.lower() not in vision.IMAGE_EXT:
        return f"ERROR: not an image file ({', '.join(sorted(vision.IMAGE_EXT))})."
    if not p.exists() or p.stat().st_size > vision.MAX_IMAGE_BYTES:
        return "ERROR: file missing or larger than 10MB."
    try:
        return await asyncio.to_thread(vision.analyze, Path(p).read_bytes(), question)
    except Exception as e:
        return f"ERROR: {e}"
