import base64
import io
import os
import subprocess
import wave


def normalize(raw):
    if not raw:
        raise ValueError("I didn't hear anything. Try again.")
    try:
        result = subprocess.run(
            ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
             "-protocol_whitelist", "pipe", "-i", "pipe:0", "-vn", "-t", "61",
             "-af", "highpass=f=75,afftdn=nf=-28,dynaudnorm",
             "-ar", "16000", "-ac", "1", "-f", "s16le", "pipe:1"],
            input=raw, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=12, check=True,
        )
    except FileNotFoundError as error:
        raise RuntimeError("FFmpeg is required for recordings.") from error
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
        raise ValueError("This recording couldn't be read. Try a short voice note.") from error
    pcm = result.stdout
    if len(pcm) < 32000:
        raise ValueError("The recording was too short. Speak for at least one second.")
    if len(pcm) > 60 * 32000:
        raise ValueError("Keep the voice note under 60 seconds.")
    if max(abs(n) for n in memoryview(pcm).cast("h")) < 250:
        raise ValueError("I couldn't hear speech. Please try again.")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        wav.writeframes(pcm)
    return buffer.getvalue()


async def transcribe(client, key, wav, glossary):
    payload = {
        "audio": base64.b64encode(wav).decode("ascii"),
        "context": {"app": {"name": "Munim", "type": "ai"}, "dictionary_context": glossary},
    }
    if langs := os.getenv("WISPR_LANGUAGES", "").strip():
        payload["language"] = [lang.strip() for lang in langs.split(",") if lang.strip()]
    response = await client.post(
        "https://platform-api.wisprflow.ai/api/v1/dash/api",
        headers={"Authorization": f"Bearer {key}"}, json=payload,
    )
    response.raise_for_status()
    return response.json()["text"].strip()
