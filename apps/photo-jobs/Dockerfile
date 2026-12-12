# Photo Jobs. Built on the NAS by workflow 12's photos action, from this folder.
FROM python:3.12.16-alpine3.24

# ExifTool reads and writes the recording dates; libvips (with HEIC) makes the thumbnails the
# page shows. FFmpeg supplies video poster frames. The service itself is the Python standard library.
RUN apk add --no-cache exiftool vips-tools vips-heif ffmpeg

WORKDIR /app
COPY photo_jobs ./photo_jobs
COPY web ./web

ENV PYTHONUNBUFFERED=1 MEDIA_ROOT=/media STATE_DIR=/state PORT=8099
EXPOSE 8099
CMD ["python3", "-m", "photo_jobs.server"]
