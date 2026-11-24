from __future__ import annotations

import json
import re
import subprocess
import wave
from pathlib import Path

import imageio_ffmpeg

film = json.loads(Path('/tmp/hs_local_film_output.json').read_text(encoding='utf-8'))
run_id = film['run_id']
run_manifest_path = Path(film['run_manifest_path'])
artifacts_manifest_path = Path(film['artifacts_manifest_path'])
summary_path = Path(film['run_summary_path'])
subtitles_path = Path(film['subtitles_path'])
video_path = Path(film['output_video_path'])

run_manifest = json.loads(run_manifest_path.read_text(encoding='utf-8'))
artifacts = json.loads(artifacts_manifest_path.read_text(encoding='utf-8'))
summary = json.loads(summary_path.read_text(encoding='utf-8'))

narration_paths = [Path(item['path']) for item in artifacts if item.get('kind') == 'narration_segment']

print('run_id=', run_id)
print('manifest_status=', run_manifest.get('status'))
print('manifest_mode=', run_manifest.get('mode'))
print('summary_speech_provider=', summary.get('speech_provider'))
print('summary_expected_duration=', summary.get('expected_duration_sec'))
print('summary_measured_duration=', summary.get('measured_duration_sec'))
print('video_exists=', video_path.exists(), 'size=', video_path.stat().st_size if video_path.exists() else -1)
print('subtitles_exists=', subtitles_path.exists(), 'size=', subtitles_path.stat().st_size if subtitles_path.exists() else -1)

print('narration_count=', len(narration_paths))
for p in narration_paths:
    with wave.open(str(p), 'rb') as w:
        duration = w.getnframes() / float(w.getframerate())
        print(
            'narration=',
            str(p),
            'rate=',
            w.getframerate(),
            'channels=',
            w.getnchannels(),
            'duration=',
            round(duration, 3),
            'bytes=',
            p.stat().st_size,
        )

print('--- subtitles preview ---')
print('\n'.join(subtitles_path.read_text(encoding='utf-8').splitlines()[:28]))

try:
    probe = subprocess.run(
        [
            'ffprobe',
            '-v',
            'error',
            '-show_entries',
            'format=duration',
            '-show_streams',
            '-of',
            'json',
            str(video_path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    payload = json.loads(probe.stdout)
    print('ffprobe_ok=True')
    print('ffprobe_duration=', payload.get('format', {}).get('duration'))
    audio_streams = [s for s in payload.get('streams', []) if s.get('codec_type') == 'audio']
    video_streams = [s for s in payload.get('streams', []) if s.get('codec_type') == 'video']
    print('audio_streams=', len(audio_streams), 'video_streams=', len(video_streams))
except Exception as exc:  # pragma: no cover
    print('ffprobe_ok=False', repr(exc))

ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe()
decode = subprocess.run(
    [ffmpeg_bin, '-v', 'error', '-i', str(video_path), '-f', 'null', '-'],
    capture_output=True,
    text=True,
)
print('decode_exit_code=', decode.returncode)
print('decode_stderr_empty=', decode.stderr.strip() == '')

meta = subprocess.run([ffmpeg_bin, '-i', str(video_path)], capture_output=True, text=True)
match = re.search(r'Duration: (\d+):(\d+):(\d+\.\d+)', meta.stderr)
if match:
    hours, minutes, seconds = match.groups()
    video_duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    print('video_duration_sec=', round(video_duration, 3))
else:
    video_duration = None
    print('video_duration_sec=unknown')

time_ranges = [line for line in subtitles_path.read_text(encoding='utf-8').splitlines() if '-->' in line]
if time_ranges:
    last = time_ranges[-1].split('-->')[-1].strip()
    hh, mm, rest = last.split(':')
    ss, ms = rest.split(',')
    subtitle_end = int(hh) * 3600 + int(mm) * 60 + int(ss) + int(ms) / 1000.0
    print('last_subtitle_end_sec=', round(subtitle_end, 3))
    if video_duration is not None:
        print('video_minus_subtitle_end_sec=', round(video_duration - subtitle_end, 3))
