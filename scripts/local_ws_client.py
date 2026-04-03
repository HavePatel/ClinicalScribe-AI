import argparse
import asyncio
import io
import json
from pathlib import Path

from pydub import AudioSegment
import websockets


async def receive_messages(websocket) -> None:
    try:
        async for message in websocket:
            try:
                payload = json.loads(message)
            except json.JSONDecodeError:
                print(f"[server:text] {message}")
                continue
            print(f"[server:json] {json.dumps(payload, indent=2)}")
    except websockets.ConnectionClosed:
        print("[client] server closed the connection")


async def stream_audio(
    uri: str,
    audio_segments: list[bytes],
    audio_format: str,
    chunk_interval: float,
    send_finish: bool,
    settle_seconds: float,
) -> None:
    print(f"[client] connecting to {uri}")

    async with websockets.connect(uri, max_size=None) as websocket:
        receiver = asyncio.create_task(receive_messages(websocket))

        try:
            await websocket.send(
                json.dumps(
                    {
                        "type": "CONFIG",
                        "audio_format": audio_format,
                        "stream_mode": "segment",
                    }
                )
            )
            print(f"[client] sent CONFIG audio_format={audio_format} stream_mode=segment")

            for index, chunk in enumerate(audio_segments, start=1):
                await websocket.send(chunk)
                print(f"[client] sent segment={index} bytes={len(chunk)}")
                await asyncio.sleep(chunk_interval)

            if send_finish:
                payload = json.dumps({"type": "FINISH_VISIT"})
                await websocket.send(payload)
                print("[client] sent FINISH_VISIT")

            print(f"[client] waiting {settle_seconds:.1f}s for backend responses")
            await asyncio.sleep(settle_seconds)
        finally:
            receiver.cancel()
            try:
                await receiver
            except asyncio.CancelledError:
                pass


def build_audio_segments(
    audio_file: Path,
    source_format: str | None,
    segment_seconds: int,
    export_format: str,
) -> list[bytes]:
    audio = AudioSegment.from_file(audio_file, format=source_format)
    segment_ms = segment_seconds * 1000
    segments: list[bytes] = []
    for start_ms in range(0, len(audio), segment_ms):
        piece = audio[start_ms : start_ms + segment_ms]
        if len(piece) == 0:
            continue
        buffer = io.BytesIO()
        piece.export(buffer, format=export_format)
        segments.append(buffer.getvalue())
    return segments


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Local WebSocket client for ClinicalScribe stream testing."
    )
    parser.add_argument(
        "--server",
        default="ws://127.0.0.1:8000",
        help="Base websocket server URL. Default: ws://127.0.0.1:8000",
    )
    parser.add_argument(
        "--visit-id",
        default="local-test-visit",
        help="Visit identifier for the stream route.",
    )
    parser.add_argument(
        "--audio-file",
        required=True,
        help="Path to a local WebM/Opus audio file to stream.",
    )
    parser.add_argument(
        "--source-format",
        default=None,
        help="Optional input format override for loading the source file.",
    )
    parser.add_argument(
        "--chunk-interval",
        type=float,
        default=0.5,
        help="Delay in seconds between websocket segment sends.",
    )
    parser.add_argument(
        "--segment-seconds",
        type=int,
        default=5,
        help="Length of each self-contained audio segment in seconds.",
    )
    parser.add_argument(
        "--audio-format",
        default="wav",
        help="Format to send to the backend for local testing. Default: wav",
    )
    parser.add_argument(
        "--no-finish",
        action="store_true",
        help="Do not send the FINISH_VISIT control message after streaming.",
    )
    parser.add_argument(
        "--settle-seconds",
        type=float,
        default=20.0,
        help="How long to keep the socket open after sending all segments. Default: 20",
    )
    return parser.parse_args()


async def main() -> None:
    args = parse_args()
    audio_file = Path(args.audio_file).expanduser().resolve()
    if not audio_file.exists():
        raise FileNotFoundError(f"Audio file not found: {audio_file}")

    audio_segments = build_audio_segments(
        audio_file=audio_file,
        source_format=args.source_format,
        segment_seconds=args.segment_seconds,
        export_format=args.audio_format,
    )
    print(f"[client] prepared {len(audio_segments)} self-contained segments from {audio_file}")

    server = args.server.rstrip("/")
    uri = f"{server}/ws/stream/{args.visit_id}"
    await stream_audio(
        uri=uri,
        audio_segments=audio_segments,
        audio_format=args.audio_format,
        chunk_interval=args.chunk_interval,
        send_finish=not args.no_finish,
        settle_seconds=args.settle_seconds,
    )


if __name__ == "__main__":
    asyncio.run(main())
