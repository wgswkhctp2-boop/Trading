#!/usr/bin/env bash
# Puts the paper account and the agent pair on one Google Cloud server. Run it in Cloud Shell:
#   curl -fsSL https://raw.githubusercontent.com/wgswkhctp2-boop/Trading/pattern-research/deploy/google-cloud.sh -o setup.sh && bash setup.sh
# Safe to run again: it uses the server it finds and keeps the paper account and the saved key.
set -euo pipefail

ZONE=${ZONE:-us-central1-a} # one of the regions in Google's free tier
VM=${VM:-trading}
RAW=https://raw.githubusercontent.com/wgswkhctp2-boop/Trading

say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
stop() { printf '\nStopped: %s\n' "$*" >&2; exit 1; }

command -v gcloud >/dev/null || stop "run this in Google Cloud Shell: https://shell.cloud.google.com"

project=$(gcloud config get-value project 2>/dev/null || true)
if [ -z "$project" ] || [ "$project" = "(unset)" ]; then
  say "Your projects:"
  gcloud projects list --format="value(projectId)"
  read -rp "Type the project to use: " project
  [ -n "$project" ] || stop "no project. Create one at https://console.cloud.google.com/projectcreate"
  gcloud config set project "$project" --quiet
fi
say "Project: $project"

gcloud services enable compute.googleapis.com --quiet ||
  stop "Google refused to turn on servers. The project usually needs billing: https://console.cloud.google.com/billing"

servers=$(gcloud compute instances list --format="value(name,zone.basename(),status)")
if [ -n "$servers" ]; then
  say "Servers you already have:"
  echo "$servers"
  first=$(echo "$servers" | awk 'NR==1 {print $1}')
  read -rp "Use which one? Enter = $first, or type new: " answer
  [ "${answer:-$first}" = new ] || VM=${answer:-$first}
fi

line=$(echo "$servers" | awk -v vm="$VM" '$1 == vm {print; exit}')
if [ -n "$line" ]; then
  ZONE=$(echo "$line" | awk '{print $2}')
  if [ "$(echo "$line" | awk '{print $3}')" != RUNNING ]; then
    say "Starting $VM"
    gcloud compute instances start "$VM" --zone "$ZONE" --quiet
  fi
else
  say "New server: $VM, e2-micro with a 30 GB standard disk, in $ZONE"
  echo "Google's free tier covers one server like this a month. Anything above the free"
  echo "limits, such as a second server or more than 1 GB of traffic, is billed to you."
  read -rp "Create it? Type yes: " answer
  [ "$answer" = yes ] || stop "nothing was created."
  gcloud compute instances create "$VM" --zone "$ZONE" --machine-type e2-micro \
    --image-family debian-12 --image-project debian-cloud \
    --boot-disk-size 30GB --boot-disk-type pd-standard \
    --no-service-account --no-scopes --quiet
fi

on_server() { gcloud compute ssh "$VM" --zone "$ZONE" --quiet "$@"; }

say "Connecting (a new server needs up to a minute)"
for try in 1 2 3 4 5 6 7 8; do
  on_server --command true >/dev/null 2>&1 && break
  [ "$try" -lt 8 ] || stop "could not connect to $VM. Wait a minute and run this again."
  sleep 10
done

say "Installing the paper account"
on_server --command "curl -fsSL $RAW/main/deploy/install-paper-account.sh -o /tmp/paper.sh && sudo bash /tmp/paper.sh"

say "Installing the agents"
on_server --command "curl -fsSL $RAW/pattern-research/deploy/install-agents.sh -o /tmp/agents.sh && sudo bash /tmp/agents.sh"

say "Fluence key"
on_server -- -t sudo agents-key ||
  echo "The key was not saved. Everything else is installed; run this script again to retry."

say "Is the paper account running?"
on_server --command "systemctl is-active paper-account; sudo journalctl -u paper-account -n 5 --no-pager" || true

say "Done. To run the agents later, in Cloud Shell:"
echo "  gcloud compute ssh $VM --zone $ZONE -- -t agents --ideas 2 --dry-run"
echo "Leave out --dry-run to also test and save the ideas."
