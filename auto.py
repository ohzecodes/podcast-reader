#!/usr/bin/env python3
"""
auto_transcript_opener.py

Automatically opens Apple Podcast episodes and clicks the Transcript button
to trigger transcript downloads, so your podcast server (server.py) can pick
them up without manual interaction.

Usage:
    python3 auto_transcript_opener.py              # Run once
    python3 auto_transcript_opener.py --watch      # Keep running, check every 10 minutes
    python3 auto_transcript_opener.py --interval 5 # Check every 5 minutes
"""

import os
import sqlite3
import shutil
import tempfile
import subprocess
import time
import argparse
import sys

# ── Config ────────────────────────────────────────────────────────────────────
PODCAST_BASE = os.path.expanduser(
    "~/Library/Group Containers/243LU875E5.groups.com.apple.podcasts"
)
DB_PATH          = os.path.join(PODCAST_BASE, "Documents/MTLibrary.sqlite")
TTML_DIR         = os.path.join(PODCAST_BASE, "Library/Cache/Assets/TTML")
DELAY_APP_LOAD   = 10   # seconds to wait for Podcasts app to open the episode
DELAY_TRANSCRIPT = 10   # seconds to wait after clicking Transcript for file to appear
DELAY_NEXT       = 1  # seconds to wait before moving to the next episode
# ──────────────────────────────────────────────────────────────────────────────


def get_episodes_without_transcripts(show_id: str = ""):
    """Return a list of (episode_id, title, podcast_title) for
    episodes that have no corresponding TTML file yet.
    If show_id is provided, only return episodes from that show."""
    if not os.path.exists(DB_PATH):
        print(f"[ERROR] Apple Podcasts database not found:\n  {DB_PATH}")
        sys.exit(1)

    # Collect transcript episode IDs that already exist on disk
    existing_ids = set()
    if os.path.exists(TTML_DIR):
        for root, _, files in os.walk(TTML_DIR):
            for f in files:
                if f.endswith(".ttml"):
                    parts = f.split("transcript_")
                    if len(parts) > 1:
                        raw = parts[1].split(".ttml")[0].split("-")[0]
                        if raw.isdigit():
                            existing_ids.add(raw)

    with tempfile.TemporaryDirectory() as tmp:
        tmp_db = os.path.join(tmp, "MTLibrary.sqlite")
        shutil.copy2(DB_PATH, tmp_db)
        wal = DB_PATH + "-wal"
        if os.path.exists(wal):
            shutil.copy2(wal, tmp_db + "-wal")

        conn = sqlite3.connect(tmp_db)
        cur  = conn.cursor()

        if show_id:
            cur.execute("""
                SELECT CAST(e.ZSTORETRACKID AS TEXT),
                       e.ZCLEANEDTITLE,
                       p.ZTITLE
                FROM   ZMTEPISODE e
                LEFT JOIN ZMTPODCAST p ON e.ZPODCAST = p.Z_PK
                WHERE  e.ZSTORETRACKID IS NOT NULL
                AND    CAST(p.ZSTORECOLLECTIONID AS TEXT) = ?
            """, (show_id,))
        else:
            cur.execute("""
                SELECT CAST(e.ZSTORETRACKID AS TEXT),
                       e.ZCLEANEDTITLE,
                       p.ZTITLE
                FROM   ZMTEPISODE e
                LEFT JOIN ZMTPODCAST p ON e.ZPODCAST = p.Z_PK
                WHERE  e.ZSTORETRACKID IS NOT NULL
            """)

        rows = cur.fetchall()
        conn.close()

    missing = [r for r in rows if r[0] not in existing_ids]
    return missing  # list of (ep_id, ep_title, pod_title)


def ask_show_id() -> str:
    """Prompt the user to enter the Apple Podcasts show ID."""
    print("Enter the Apple Podcasts show ID.")
    print("You can find it in the show URL, e.g.:")
    print("  https://podcasts.apple.com/podcast/my-show/id1234567890  →  1234567890\n")
    while True:
        raw = input("Show ID (or press Enter to process all shows): ").strip()
        if raw == "":
            return ""
        if raw.isdigit():
            return raw
        print("  Invalid — please enter numbers only.\n")


def episode_url(show_id: str, episode_id: str) -> str:
    """Build a podcasts:// deep-link URL for a specific episode."""
    return f"podcasts://podcasts.apple.com/podcast/id{show_id}?i={episode_id}"


def open_episode(show_id: str, episode_id: str):
    """Open the episode in Apple Podcasts via its deep-link URL."""
    url = episode_url(show_id, episode_id)
    subprocess.run(["open", url], check=False)


def click_transcript_button():
    """
    Use AppleScript to click the Transcript button inside the now-playing
    episode view in the Podcasts app.

    The button has no name but has a description containing "Transcript".
    Returns True if a click was attempted, False if the button wasn't found.
    """
    applescript = """
    tell application "Podcasts"
        activate
    end tell

    delay 1

    tell application "System Events"
        tell process "Podcasts"
            -- Button has no name but description contains "Transcript"
            try
                set allButtons to entire contents of window 1
                repeat with el in allButtons
                    try
                        if role of el is "AXButton" then
                            set elDesc to description of el
                            if elDesc contains "Transcript" then
                                click el
                                return "clicked:" & elDesc
                            end if
                        end if
                    end try
                end repeat
            end try

            return "not-found"
        end tell
    end tell
    """
    result = subprocess.run(
        ["osascript", "-e", applescript],
        capture_output=True, text=True
    )
    output = result.stdout.strip()
    if output.startswith("clicked"):
        print(f"    ✓ Transcript button clicked ({output})")
        return True
    else:
        # Last resort: try via the View menu in the menu bar
        return click_transcript_via_menu()


def click_transcript_via_menu():
    """Fallback: try to find a Transcript option in the Podcasts menu bar."""
    applescript = """
    tell application "System Events"
        tell process "Podcasts"
            try
                click menu item "Transcript" of menu "View" of menu bar 1
                return "menu-clicked"
            end try
            return "not-found"
        end tell
    end tell
    """
    result = subprocess.run(
        ["osascript", "-e", applescript],
        capture_output=True, text=True
    )
    output = result.stdout.strip()
    if output == "menu-clicked":
        print("    ✓ Transcript opened via menu bar")
        return True
    print("    ✗ Transcript button not found (episode may not have a transcript)")
    return False


def ttml_appeared(episode_id: str, timeout: int = DELAY_TRANSCRIPT) -> bool:
    """Poll the TTML directory until the episode's transcript file appears."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if os.path.exists(TTML_DIR):
            for root, _, files in os.walk(TTML_DIR):
                for f in files:
                    if f.endswith(".ttml") and episode_id in f:
                        return True
        time.sleep(0.5)
    return False


def run_once(verbose=True):
    show_id = ask_show_id()

    all_episodes = get_episodes_without_transcripts(show_id)

    # Filter by show ID if provided — match against ZSTORETRACKID prefix or just use all
    if show_id:
        episodes = all_episodes
        print(f"\nUsing show ID: {show_id}")
    else:
        episodes = all_episodes
        print(f"\nProcessing all shows.")

    if not episodes:
        print("✅  All episodes already have transcripts — nothing to do.")
        return 0

    print(f"Found {len(episodes)} episode(s) without transcripts.\n")
    print("⚠️  Note: This script needs Accessibility permission to click UI buttons.")
    print("   If nothing happens, go to System Settings → Privacy & Security →")
    print("   Accessibility and add Terminal (or your Python app).\n")

    newly_fetched = 0
    for idx, (ep_id, ep_title, pod_title) in enumerate(episodes, 1):
        label = f"[{idx}/{len(episodes)}] {pod_title or '?'} — {ep_title or ep_id}"
        if verbose:
            print(f"  Opening  {label}")

        # Step 1: Open the episode in Podcasts via deep-link
        open_episode(show_id, ep_id)

        # Step 2: Wait for the app to fully load the episode
        time.sleep(DELAY_APP_LOAD)

        # Step 3: Click the Transcript button via AppleScript
        clicked = click_transcript_button()

        if clicked:
            # Step 4: Wait for the TTML file to appear on disk
            appeared = ttml_appeared(ep_id, timeout=DELAY_TRANSCRIPT)
            if appeared:
                print(f"    ✓ Transcript downloaded successfully")
                newly_fetched += 1
            else:
                print(f"    · Clicked but no file appeared yet (may take a moment)")

        time.sleep(DELAY_NEXT)

    print(f"\nDone. {newly_fetched}/{len(episodes)} new transcripts fetched.")
    return newly_fetched


def main():
    parser = argparse.ArgumentParser(
        description="Auto-open Apple Podcast episodes and click Transcript to trigger downloads."
    )
    parser.add_argument(
        "--watch", action="store_true",
        help="Keep running and re-check at a set interval."
    )
    parser.add_argument(
        "--interval", type=int, default=10,
        help="Minutes between checks when --watch is active (default: 10)."
    )
    parser.add_argument(
        "--quiet", action="store_true",
        help="Suppress per-episode output."
    )
    args = parser.parse_args()

    if args.watch:
        print(f"👁  Watch mode — checking every {args.interval} minute(s). Press Ctrl+C to stop.\n")
        try:
            while True:
                print(f"── Check @ {time.strftime('%H:%M:%S')} ──")
                run_once(verbose=not args.quiet)
                print(f"\nSleeping {args.interval}m …\n")
                time.sleep(args.interval * 60)
        except KeyboardInterrupt:
            print("\nStopped.")
    else:
        run_once(verbose=not args.quiet)


if __name__ == "__main__":
    main()
    # https://podcasts.apple.com/us/podcast/french-through-stories/id1522302143?i=1000703570496