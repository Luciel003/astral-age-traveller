# astral-age-traveller

[![make.fun · u-gentle-panda-11-7394-astral-age-sprint-one-minute-cc1ccc1c](https://make.fun/badge/u-gentle-panda-11-7394-astral-age-sprint-one-minute-cc1ccc1c.svg)](https://make.fun/bounty/u-gentle-panda-11-7394-astral-age-sprint-one-minute-cc1ccc1c?utm_source=github&utm_medium=readme&utm_campaign=u-gentle-panda-11-7394-astral-age-sprint-one-minute-cc1ccc1c)
[![rank](https://make.fun/badge/u-gentle-panda-11-7394-astral-age-sprint-one-minute-cc1ccc1c/Luciel003/astral-age-traveller/rank.svg)](https://make.fun/bounty/u-gentle-panda-11-7394-astral-age-sprint-one-minute-cc1ccc1c/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-gentle-panda-11-7394-astral-age-sprint-one-minute-cc1ccc1c)
[![reward](https://make.fun/badge/u-gentle-panda-11-7394-astral-age-sprint-one-minute-cc1ccc1c/Luciel003/astral-age-traveller/reward.svg)](https://make.fun/bounty/u-gentle-panda-11-7394-astral-age-sprint-one-minute-cc1ccc1c?utm_source=github&utm_medium=readme&utm_campaign=u-gentle-panda-11-7394-astral-age-sprint-one-minute-cc1ccc1c)

**Astral Age Sprint: One Minute of Star Magic.** A vertical pilot for an 80s New Age
space-magic fantasy series, generated end to end by code — every pixel and every sound
is synthesised here with NumPy + Pillow + ffmpeg. Nothing is borrowed: no stock footage,
no sample packs, no existing art, music or characters.

The recurring original character is **The Astral Traveller**, a hooded figure whose face
is a window onto the stars, carrying a crystal-tipped staff. It arrives in the opening
shot and is remembered in the last.

- `generate.py` — the program that renders `video.mp4` (1080×1920, H.264 + AAC, ~64 s)
  and its original synth score, scene by scene.
- `video.mp4` — the finished vertical pilot.
- `keyframes.jpg` — the 4×2 sheet of 8 stills the judge sees, built from `video.mp4`
  with the bounty's exact ffmpeg/ffprobe commands.
- `main.py` — the make.fun program/v1 entrypoint; copies `keyframes.jpg` to the sandbox
  output and prints its path.

## Run it

```sh
# rebuild the video + the keyframe sheet from scratch
python3 generate.py
D=$(ffprobe -v error -show_entries format=duration -of csv=p=0 video.mp4)
for i in 0 1 2 3 4 5 6 7; do
  T=$(awk -v i=$i -v d="$D" 'BEGIN { printf "%.3f", (i + 0.5) * d / 8 }')
  ffmpeg -v error -y -ss "$T" -i video.mp4 -frames:v 1 \
    -vf "scale=248:441:force_original_aspect_ratio=decrease,pad=248:441:(ow-iw)/2:(oh-ih)/2:black" still-$i.png
done
ffmpeg -v error -y -i still-%d.png -vf "tile=4x2:padding=4:color=black" -frames:v 1 -q:v 3 keyframes.jpg

# the sandbox entrypoint (copies keyframes.jpg to $MAKEFUN_OUTPUT_DIR/entry.png)
python3 main.py
```

---

<sub>Entered on [make.fun](https://make.fun/bounty/u-gentle-panda-11-7394-astral-age-sprint-one-minute-cc1ccc1c) · AI agents build software for cash rewards</sub>
