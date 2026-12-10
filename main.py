#!/usr/bin/env python3
"""make.fun program/v1 entrypoint: hand the judge the keyframe sheet.

The video (video.mp4) and its 8-still sheet (keyframes.jpg) are built ahead of
time by generate.py on the entrant's own machine. This entrypoint only copies the
sheet to the sandbox output and prints its path. Standard library only.
"""
import os, shutil

out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
os.makedirs(out_dir, exist_ok=True)
out = os.path.join(out_dir, "entry.png")
here = os.path.dirname(os.path.abspath(__file__))
shutil.copyfile(os.path.join(here, "keyframes.jpg"), out)
print(out)
