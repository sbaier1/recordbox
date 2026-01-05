# SBC recording script

This is a super simple script for recording + transcoding audio from a USB audio interface, specifically here a X Air XR18 mixer.

The most important goal here is simplicity: A single record/stop toggle button and an LED to indicate the status.

The only thing musicians have to do is push the button and it will record all tracks + provide the stereo mix directly as a loudness normalized V0 MP3.

I run this on a RPi4 to record to its SD card and host the files using [copyparty](https://github.com/9001/copyparty/).

Requirements:

- arecord (part of alsa)
- ffmpeg
