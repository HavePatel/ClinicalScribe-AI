"""Generate and store a doctor's Resemblyzer voiceprint in Supabase."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from dotenv import load_dotenv
from resemblyzer import VoiceEncoder, preprocess_wav
from supabase import create_client


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Enroll a doctor's voiceprint from a clean audio sample."
    )
    parser.add_argument("--doctor-id", required=True, help="UUID of the doctor row in Supabase.")
    parser.add_argument("--audio-file", required=True, help="Path to the doctor's enrollment WAV/audio file.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Compute the embedding but do not write it to Supabase.",
    )
    return parser.parse_args()


def main() -> None:
    load_dotenv()
    args = parse_args()

    supabase_url = os.getenv("SUPABASE_URL", "")
    supabase_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
    if not supabase_url or not supabase_key:
        raise RuntimeError("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be set in .env")

    audio_path = Path(args.audio_file).expanduser().resolve()
    if not audio_path.exists():
        raise FileNotFoundError(f"Audio file not found: {audio_path}")

    wav = preprocess_wav(str(audio_path))
    encoder = VoiceEncoder()
    embedding = encoder.embed_utterance(wav)
    vector = embedding.astype("float32").tolist()

    print(f"[voiceprint] computed embedding dims={len(vector)} from {audio_path}")
    if args.dry_run:
        print("[voiceprint] dry run enabled; skipping Supabase update")
        return

    client = create_client(supabase_url, supabase_key)
    response = (
        client.table("doctors")
        .update({"voiceprint": vector})
        .eq("id", args.doctor_id)
        .execute()
    )

    rows = response.data or []
    if not rows:
        raise RuntimeError(
            "No doctor row was updated. Check that --doctor-id exists in public.doctors."
        )

    print(
        "[voiceprint] updated public.doctors.voiceprint successfully for "
        f"doctor_id={args.doctor_id}"
    )
    print("[voiceprint] sample preview:", json.dumps(vector[:5]))


if __name__ == "__main__":
    main()
