#!/bin/bash
# VM startup script; runs as root on every boot, so each step is safe to repeat.
# GCP: gcloud compute instances create ... --metadata-from-file startup-script=deploy/startup.sh
command -v docker || (curl -fsSL https://get.docker.com | sh)
[ -f /swapfile ] || { fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile; }
grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
swapon -a
