"""Manual live smoke test. Run from project root with -m receiver.speech.smoke_dashscope."""
import argparse
import asyncio
from pathlib import Path
from time import perf_counter

from .adapters import CloudConfig, decode_wav, pcm_chunks
from .dashscope_adapter import DashScopeASR, DashScopeTTS, ENDPOINT
from .wording import HOTWORDS, correct, spoken


async def _paced(pcm):
    start = perf_counter()
    sent = 0
    async for chunk in pcm_chunks(pcm):
        await asyncio.sleep(max(0, start + sent / 32000 - perf_counter()))
        yield chunk
        sent += len(chunk)


async def run(source, output):
    cfg = CloudConfig.from_env()
    if cfg.asr_endpoint != ENDPOINT or cfg.tts_endpoint != ENDPOINT:
        raise ValueError("invalid endpoint")
    pcm = decode_wav(source.read_bytes())
    if output.exists() or not output.parent.is_dir():
        raise ValueError("output must be a new file in an existing directory")
    tts = DashScopeTTS(cfg, output.suffix[1:].lower())
    if len(pcm) / 32 >= cfg.timeout_ms:
        raise ValueError("increase SPEECH_TIMEOUT_MS beyond input duration")
    final = ""
    async for result in DashScopeASR(cfg).recognize(_paced(pcm), HOTWORDS):
        if result.final:
            final = result.text
    reading = spoken(correct(final))
    audio = bytearray()
    start = perf_counter()
    ttfa = None
    async for chunk in tts.synthesize(reading):
        if ttfa is None and (tts.format != "pcm" or any(chunk)):
            ttfa = (perf_counter() - start) * 1000
        audio.extend(chunk)
    with output.open("xb") as dest:
        dest.write(audio)
    timing = "TTFA" if tts.format == "pcm" else "容器校验完成耗时（非 TTFA）"
    print(f"ASR: {final}\n朗读: {reading}\nTTS {timing}: {ttfa:.1f} ms | {len(audio)} bytes | {output}")


def main():
    parser = argparse.ArgumentParser(description="手动调用百炼，上传 WAV 和识别文本，可能计费。")
    parser.add_argument("wav", type=Path, help="16 kHz 单声道 PCM16 WAV")
    parser.add_argument("output", type=Path, help="新文件，后缀 .mp3 / .wav / .pcm")
    args = parser.parse_args()
    try:
        asyncio.run(run(args.wav, args.output))
    except ModuleNotFoundError:
        parser.error("请在当前 Python 环境安装 websocket-client==1.9.0")
    except (PermissionError, TimeoutError, ConnectionError) as exc:
        parser.error(type(exc).__name__ + "，请检查鉴权、文件权限、网络或超时设置")
    except ValueError as exc:
        parser.error(str(exc))
    except Exception as exc:
        parser.error(type(exc).__name__ + "，请检查模型、音色、输入和输出路径")


if __name__ == "__main__":
    main()
