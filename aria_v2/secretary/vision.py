"""Seeing things, on your terms.

- Camera and screen capture are OFF by default (settings camera.enabled / screen.enabled) and every single use
  still asks you first. One photo per request. Nothing is recorded, nothing is saved to disk.
- Images are analysed ONLY by a model on THIS computer (Ollama). The endpoint is checked: if it isn't
  localhost/127.0.0.1, the image is not sent anywhere.
- The model is told to unload straight after answering (keep_alive 0), to give your 8GB of RAM back.
- STATE['camera'] is True only while the camera is actually open, so the interface can show it."""
import base64
import io
import json
import os
import urllib.parse
import urllib.request

import settings

STATE = {"camera": False, "screen": False}
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
MAX_IMAGE_BYTES = 10_000_000
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".gif"}


def endpoint_is_local(url):
    try:
        return (urllib.parse.urlparse(url).hostname or "").lower() in LOCAL_HOSTS
    except Exception:
        return False


def _post(url, payload):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))      # never route this through a proxy
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
    with opener.open(req, timeout=300) as r:
        return json.load(r)


def analyze(image_bytes, question="", post=None):
    base = settings.get("vision.endpoint").rstrip("/")
    if not endpoint_is_local(base):
        raise PermissionError(f"The vision endpoint ({base}) is not on this computer, so the image was NOT sent. "
                              "Aria only analyses images locally.")
    payload = {"model": settings.get("vision.model"), "stream": False, "keep_alive": 0,
               "messages": [{"role": "user", "content": question.strip() or "Describe what you see.",
                             "images": [base64.b64encode(image_bytes).decode()]}]}
    try:
        data = (post or _post)(f"{base}/api/chat", payload)
    except Exception as e:
        raise RuntimeError(f"Could not reach the local vision model ({e}). Is Ollama running, and did you run "
                           f"'ollama pull {settings.get('vision.model')}'?")
    return data["message"]["content"].strip()


def capture_camera(index=0):
    import cv2
    cap = cv2.VideoCapture(index, cv2.CAP_DSHOW) if os.name == "nt" else cv2.VideoCapture(index)
    STATE["camera"] = True
    try:
        if not cap.isOpened():
            raise RuntimeError("Could not open the camera (is another app using it, or blocked in Windows privacy settings?).")
        for _ in range(5):          # let auto-exposure settle
            cap.read()
        ok, frame = cap.read()
        if not ok:
            raise RuntimeError("The camera opened but gave no picture.")
    finally:
        cap.release()
        STATE["camera"] = False
    h, w = frame.shape[:2]
    if w > 1024:
        frame = cv2.resize(frame, (1024, int(h * 1024 / w)))
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return buf.tobytes()


def capture_screen():
    from PIL import ImageGrab
    STATE["screen"] = True
    try:
        img = ImageGrab.grab()
    finally:
        STATE["screen"] = False
    img.thumbnail((1280, 1280))
    out = io.BytesIO()
    img.convert("RGB").save(out, format="JPEG", quality=85)
    return out.getvalue()
