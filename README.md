# Daily Dose of Streamers clipper

[Privacy Policy](PRIVACY.md) · [Terms of Service](TERMS.md) · Uses **YouTube API Services**. By using this tool you agree to the [YouTube Terms of Service](https://www.youtube.com/t/terms) and the [Google Privacy Policy](https://policies.google.com/privacy).

Posts each streamer's most viral moment to the Daily Dose of Streamers channel as branded Shorts. It runs five times a day, and you can start a run by hand that makes 1, 2, 3 or 5 Shorts (one per streamer).

**How it picks a clip:** one Short per streamer, and it goes for the most viral moment, not just any spike. Candidates are the streamer's most-viewed Twitch clips from the last 7 days (clips of the same moment are added together), including clips from a stream that is live right now. If there are none, it uses chat spikes in their latest stream. The top few candidates get the chat around them downloaded, and each gets one virality score from clip views, how many people clipped it, how hard chat exploded, how much of chat was laughing (KEKW, 💀, LMAO), CLIP IT spam and how recent it is (weights under `virality:` in `config.yaml`). Then the **smart clipper** takes over: a clip or a chat spike only says roughly where the moment is, and the real highlight can be 30+ seconds earlier or later. So it first finds the **highest chat spike** near the moment (the busiest 10 seconds of chat within 45 seconds of where the clip points, CLIP IT and LOL counting most), downloads 2 minutes around that spike (1 minute before, 1 minute after), and judges what actually happened from the transcript, chat, loudness, frames and the viewers' own clips. It then cuts from the setup through the payoff to the end of the reaction (20 to 60 seconds, starting at the beginning of a sentence). With `CLAUDE_CODE_OAUTH_TOKEN` set, Claude does the judging: it looks at frames from the whole 2 minutes (a frame every 4 seconds, stamped with the time), reads the transcript and the chat timeline, and applies the channel's own viral rubric, then picks the exact in and out points; otherwise a built-in judge does. Settings are under `smart:`.

**Quality check and the spike chain:** Claude watches the biggest spike and rates its cut on 5 factors, 1 to 10 each: hook (do the first 2 seconds stop the swipe), reaction (how big and real), clarity (a stranger gets it), emotion (how funny, shocking or wild) and share (would people send it). The average is the viral score. At `quality.min_score` (6) or above it's posted. Below it, Claude watches the 2nd biggest spike, then the 3rd, but only if the 3rd is at least 70% as big as the 2nd. If none is viral, the first spike is posted anyway (`quality.fallback_to_first`). Weak spikes are remembered and never judged again. Each posted Short's score and factors are saved in `state.json`.

**Scoreboard and rivals:** every view is a point, every comment after the first on a video is a star, every subscriber is a trophy. `rivals.py` (run by the Channel stats workflow, once a day) finds 5 real channels posting streamer-clip Shorts about 10%, 20%, 50%, 100% and 500% ahead of us in views, scores them the same way from public numbers, and saves it all in `rivals.json`. Claude sees the scoreboard, the next rival to overtake and the rivals' best recent Shorts in every edit call and in the weekly rubric rewrite. Rivals are picked again once a week after we overtake one. `python rivals.py --pick` picks them again now.

**18+ content:** every clip is scanned with NudeNet, a small free model that runs on GitHub with no API key. Only the spots it finds (nude characters in GTA, for example) are blurred, and only while they're on screen. A clip that's explicit for most of its length is skipped and the next-best moment is used. Each run saves `<clip>_blurred.jpg` showing what was blurred. Settings are under `safety:`.

**Copyrighted music:** songs playing on stream get Shorts claimed or muted by YouTube, so every clip is checked before it's posted. PANNs, a free sound-recognition model, finds where music is playing. Only there, Demucs separates the voices from the song and the clip keeps just the voices, so the streamer still talks and reacts but the song is gone. Where a song's singer is the only voice, that part is muted. The rest of the clip keeps its full sound. Each clip's `.json` lists what was found under `music`. Settings are under `music:`.

**How it edits:** a 1080x1920 vertical video with the orange brand background, the streamer's picture and name at the top, a hook in big text, and big one-word captions (two when both are tiny, like "OH MY"), with the punchline word in yellow and names and numbers in cyan. Sound tags ("SCREAMS", "LAUGHING", "GASPS") show when the sound model hears them. The Short starts on the action, and pauses longer than 0.6 s where nothing loud happens are cut out (jump cuts). At the payoff the camera punches in (1.0 to 1.3 over 0.3 s), and when chat exploded, real chat lines scroll up from the bottom of the lower panel like a live chat, 3 on screen at a time. When the moment is a chat message or donation, it's shown big with an outline. Every render's first frame is checked before upload, so a Short never opens on empty panels. Settings are under `cut:`, `captions:` and `payoff:`. The layout is picked per clip: **split** (facecam on top, whole screen below) when the stream has a good facecam, **pip** (gameplay big with a small facecam box in the corner) when the facecam is small or the moment is all about the game, **cam** (full camera) for Just Chatting, **game** when there's no camera, and **duo** (the streamer's camera on top, the other person below) when Claude says the moment is between two people on screen (a call, collab, raid or guest) and the other face is found. In the single-panel layouts the crop follows the action or the streamer's face, smoothly. Audio is levelled to YouTube loudness.

**Live streams:** the **Live watcher** workflow is always on, 24/7, with nothing to fill in. It reads the five streamers' live chats and measures chat speed per 1,000 viewers (messages a minute ÷ viewers/1000). When it jumps to `live.jump` (3) times that stream's own normal and chat is reacting, it starts **Clip now** for that moment, which cuts it from the stream's live VOD, edits it and posts it, usually within about 10 minutes. At most `live.max_per_day` (2) live Shorts are posted a day. The watcher also starts **Daily clips** for each posting time, because GitHub runs its hourly schedule only a few times a day. **Each streamer gets one Short a day:** once they have one, live or scheduled, they're checked off, and the scheduled times only fill in for streamers who didn't get a live one. Chat is checked every second, so a 30-second moment is caught while it happens; there are no gaps between watcher runs either (each run starts its replacement and hands over once the new one is warmed up). Every minute while someone is live, the watcher's log shows each stream's chat speed now, normally and at its peak per 1,000 viewers, so you can tune `live.jump` (those log lines are only a summary). With `live.post: false` Clip now only makes the video (download it from the run's Artifacts). A streamer with VODs turned off can't be clipped live.

**How it posts:** it writes the hook, title, description, hashtags and a first comment, then uploads the clip and posts the comment. By default a built-in writer does this with no API key: it reads what chat was spamming to tell what kind of moment it was (funny, hype, shocking, a fail or rage) and fills tested Shorts patterns, using a punchy line from the transcript when there is one. You can also let your Claude subscription write them instead (step 3). The clip is uploaded to YouTube and the comment is posted. YouTube's API can't pin comments, so pin it in YouTube Studio if you want.

## Setup (about 30 minutes, once)

### 1. GitHub repo
Create a **private** repo (for example `daily-dose-clipper`) and put these files in it.

### 2. Twitch keys (to find the latest streams)
Go to https://dev.twitch.tv/console/apps, then **Register Your Application**. Use name `daily-dose-clipper`, OAuth redirect `http://localhost`, and category **Application Integration**. Copy the **Client ID**, then make a **Client Secret**.

### 3. Optional: let your Claude subscription help
You can skip this step: everything has a built-in version that needs no key. With Claude Code installed on any computer (https://claude.com/claude-code), run `claude setup-token` and save the token as the secret `CLAUDE_CODE_OAUTH_TOKEN` (`gh secret set CLAUDE_CODE_OAUTH_TOKEN --repo <you>/daily-dose-clipper`). It uses your Claude plan (Pro or Max), shared with your own use, so the clipper keeps it to a minimum (settings under `ai:` in `config.yaml`, all in `engine/ai.py`):

- **Viral pick:** when the top 2-3 moments score within 25% of each other, one call shows Claude their numbers, clip titles and a few chat lines and lets it pick the real one. A clear winner needs no call.
- **The edit:** one call per Short (on Sonnet) watches the moment through 2-3 contact sheets of frames, reads what was said and what chat did, and gets the cut, viral score, title, hook, first comment and layout (split / pip / cam) together. Titles posted in the last 3 weeks are listed so they aren't reused.
- **Viral rubric, learned from our views:** `engine/learn.py` joins `history.json` (views) with `state.json` (what each Short was) and shows Claude, in every edit call, which of our Shorts did best and worst and how streamers, layouts and lengths compare (each Short measured at 3 days old, and compared with Shorts from the same week since the channel is growing). Once a week one call rewrites the rubric from those numbers (saved in `ai_state.json` under `rubric`). Run `python engine/learn.py` to see it.
- **Smart templates:** once a week, one call writes fresh title and hook patterns for the built-in writer.

Every call is one turn with no tools, with a hard limit of 16 a day. Answers are cached in `ai_state.json`. If the token is missing, the limit is reached or a call fails, the built-in logic is used and the run carries on. If the token is rejected, Claude is skipped for the rest of the run, the log says **CLAUDE IS NOT CONNECTED**, and `ai_state.json` records `auth_error`. After changing the token, run the **Check Claude** workflow (Actions tab): it says in a minute whether Claude is connected and can see pictures.

### 4. YouTube upload access
1. Go to https://console.cloud.google.com/, create a project, and enable **YouTube Data API v3**.
2. Under **OAuth consent screen**, choose External and add your Google account as a test user.
3. Under **Credentials**, create an **OAuth client ID** of type **Desktop app** and download it as `client_secret.json`.
4. On any computer with Python: `pip install google-auth-oauthlib`, then run `python setup_youtube.py`. Sign in and pick the Daily Dose of Streamers channel. It prints three values.
5. **Important:** Google locks videos uploaded through a new, unaudited API project to **private**. Apply for the audit at https://support.google.com/youtube/contact/yt_api_form so uploads can be public. Until it's approved, the engine works, but you have to make each video public yourself in YouTube Studio.
6. While the consent screen is in "Testing", the refresh token expires after 7 days. Set it to "In production" to avoid that.

### 5. Add the secrets
In the repo, go to **Settings > Secrets and variables > Actions > New repository secret** and add:

| Secret | From |
|---|---|
| `TWITCH_CLIENT_ID` | step 2 |
| `TWITCH_CLIENT_SECRET` | step 2 |
| `CLAUDE_CODE_OAUTH_TOKEN` (optional) | step 3 |
| `YT_CLIENT_ID` | step 4 |
| `YT_CLIENT_SECRET` | step 4 |
| `YT_REFRESH_TOKEN` | step 4 |

### 6. Test, then go live
- Under **Actions > Daily clips > Run workflow**, pick how many Shorts (1, 2, 3 or 5) and which streamer (or all), and leave "dry run" ticked. When it finishes, download the video from the run's **Artifacts** and check it.
- Once it looks right, the schedule takes over: one Short at each of the `post_times` in `config.yaml` (weekdays 12:00, 14:00, 17:00, 19:00 and 21:00 US Eastern; weekends `post_times_weekend`: 10:00, 13:00, 16:00, 18:00 and 21:00; daylight saving is handled automatically), one streamer each, so all five get a Short every day, spread out. The workflow checks every hour; about an hour before a posting time it makes the Short, waits, and posts it on time. It never uploads more than 6 a day, which is YouTube's free quota, and never posts a moment that was already posted. The first real run also sets the channel's country to `channel_country` (US) through the API if it isn't already, and uploads are marked English, which helps YouTube show them to US viewers.

## Settings (`config.yaml`)
- `privacy: private` makes uploads private so you can check each one first.
- Layout is automatic (see above). Each run saves `<clip>_camera.jpg` in the download showing the facecam it found. If it's wrong for a streamer, set `cam: [x, y, width, height]` (fractions of the screen) for them, and `layout: split` (or pip / cam / game) to force a layout.
- `safety.threshold`: lower blurs more, with more false alarms. `safety.enabled: false` turns the scan off.
- `music.threshold`: lower catches quieter background music. `music.enabled: false` turns the music check off.
- `live.fast_lane: true` lets strong live moments go out within the hour even when the streamer already had a Short today (Claude must rate them `live.fast_min_score`, 7.5, or more; at most `live.fast_max_per_day`, 2, extra a day; they count toward the 6 uploads a day).
- `live.post: true` lets Clip now upload. `live.jump` sets how far above its normal chat must go to count as viral.
- `whisper_model`: `small` is a good balance. `medium` gives better subtitles but runs slower.
- Each streamer's Twitch `login`. Streamers who mostly stream on YouTube or Kick are turned off (`enabled: false`) because TwitchDownloader only supports Twitch.

## Limits to know
- **Copyright:** clips are the streamers' content. Unpermitted clips can get claims or strikes, and three strikes deletes the channel. Join their clip programs or ask permission (see the launch plan).
- **YouTube quota:** 10,000 units a day. An upload costs 1,600, a comment 50 and a like 50, so 5 a day with likes fits and 6 is the most (on a 6-upload day some likes are skipped). The API cannot like, heart or pin comments.
- **Live clipping** needs the stream to be public on Twitch. Live moments are cut from the stream's live VOD, so a streamer needs VODs turned on.
- **Costs:** GitHub Actions is free for public repos. Private repos get 2,000 free minutes a month, and each run takes about 10 to 20 minutes, so 5 runs a day may go over. Titles cost nothing with the built-in writer. With the subscription option, they count toward your Claude plan's usage.

## Channel stats for School OS
The **Channel stats** workflow runs every 30 minutes. It reads the channel's subscribers, views and the Shorts posted today from YouTube (read-only, about 3 of the 10,000 daily quota units) with the same three `YT_` secrets, and saves them to `channel.json`. Apps read it from
`https://raw.githubusercontent.com/simeonscape/daily-dose-clipper/main/channel.json`, so no API key ever goes into an app. `state.json` next to it says which streamer each Short is.
