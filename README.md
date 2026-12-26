# AI Daily Digest

A small Python script that collects the day's AI news from about 80 sources, uses Google Gemini to pick and summarize the 10–15 stories that matter most in plain English, and emails you a clean digest every day.

**What makes it useful**
- **Top Stories first.** The three biggest stories of the day lead the email, each with a one-line "why it matters".
- **Big stories are hard to miss.** When several outlets report the same thing, the script notices and ranks that story higher.
- **No repeats.** It remembers what it sent during the last week and leaves those stories out.
- **Fact-checked summaries.** A second AI pass compares every summary with its source text and fixes anything the source does not support. Links are always real links from the feeds, never invented.
- **Low noise.** Focused on new models and tools you can try, and on industry news. Research is limited to the few most-upvoted papers.

**Sources**
- *Official company blogs:* OpenAI, Anthropic, Google, Google DeepMind, Microsoft, Meta, Mistral, Cohere, NVIDIA, Hugging Face, AWS, Apple, GitHub, Databricks and more.
- *Tech and business press:* TechCrunch, The Verge, Ars Technica, MIT Tech Review, Wired, VentureBeat, The Decoder, SiliconANGLE, Financial Times, Bloomberg, CNBC, NYT, Axios, ZDNet and more.
- *Aggregators:* Techmeme, Google News, AlphaSignal, Hacker News.
- *Expert newsletters:* Simon Willison, Latent Space, TLDR AI, Import AI, Last Week in AI, The Rundown, The Neuron, One Useful Thing and more.
- *Trackers:* GitHub Trending, Hugging Face trending models and top papers, Product Hunt.

**Cost:** Free. Gemini's free tier is enough. Claude is an optional paid backup.

---

## What you need

- A Windows, Mac or Linux computer that is on at least once a day (on Windows, waking it from sleep counts)
- Python 3.9 or newer
- A Gmail account to send the emails from (a separate one is recommended)
- A free Google Gemini API key

Setup takes about 15 minutes.

---

## Step 1: Install Python

**Windows**
1. Go to https://www.python.org/downloads/ and download the latest Python 3.
2. Run the installer. On the first screen, **tick "Add python.exe to PATH"** before clicking *Install Now*.
3. Open **Command Prompt** (press `Win`, type `cmd`, press Enter) and check it works:
   ```
   py -3 --version
   ```
   You should see something like `Python 3.13.x`.

**Mac / Linux**
Python 3 is usually preinstalled. Check with `python3 --version`. If it's missing, install it from python.org (Mac) or your package manager (Linux).

---

## Step 2: Get the project

Either download the ZIP from GitHub (green **Code** button, then **Download ZIP**, then unzip it), or clone it:
```
git clone https://github.com/tanvirahmed1732/ai-daily-digest.git
```

Put the folder somewhere permanent, for example `C:\AI-Digest`. The daily schedule depends on this path, so don't move the folder later.

---

## Step 3: Install the required package

Open Command Prompt (or Terminal) **inside the project folder**.

*Windows tip:* open the folder in File Explorer, click the address bar, type `cmd` and press Enter.

Then run:

**Windows**
```
py -3 -m pip install -r requirements.txt
```
**Mac / Linux**
```
python3 -m pip install -r requirements.txt
```

---

## Step 4: Create a Gmail App Password

Gmail won't let scripts log in with your normal password. You need an **App Password**.

1. Sign in to the Gmail account that will **send** the digest.
2. Turn on 2-Step Verification if it isn't on already: https://myaccount.google.com/signinoptions/twosv
3. Open https://myaccount.google.com/apppasswords
4. Type a name such as `AI Digest` and click **Create**.
5. Copy the 16-character password it shows (e.g. `abcd efgh ijkl mnop`). **You only see it once.**

> If the App Passwords page says "not available", 2-Step Verification is not on yet, or the account is a work/school account whose admin has disabled it. Use a personal Gmail account instead.

---

## Step 5: Get a free Gemini API key

1. Go to https://aistudio.google.com/apikey and sign in with any Google account.
2. Click **Create API key** and copy it. It starts with `AIza...`.

*(Optional)* If you also have an Anthropic account, create a key at https://console.anthropic.com/. It's used only when Gemini is down. Without it, the script falls back to a simpler keyword-based selection on those days.

---

## Step 6: Create your `config.env`

1. In the project folder, make a copy of `config.env.example` and rename the copy to **`config.env`**.
   - *Windows:* if you can't see file extensions, in File Explorer click **View**, then **Show**, then **File name extensions**, so you don't end up with `config.env.txt`.
2. Open `config.env` in Notepad (or any text editor) and fill in:

| Setting | What to put | Example |
|---|---|---|
| `GMAIL_SENDER` | The Gmail address from Step 4 | `mydigest@gmail.com` |
| `GMAIL_APP_PASSWORD` | The 16-character App Password | `abcd efgh ijkl mnop` |
| `GMAIL_RECIPIENTS` | Who gets the email, comma-separated | `me@gmail.com,friend@yahoo.com` |
| `GEMINI_API_KEY` | Key from Step 5 | `AIzaSy...` |
| `ANTHROPIC_API_KEY` | Optional, leave blank if none | |
| `TIMEZONE_OFFSET_HOURS` | Your hours from UTC | `6` Bangladesh, `5.5` India, `0` UK, `-5` New York |
| `TIMEZONE_LABEL` | Optional name shown in the email | `Asia/Dhaka` |

Don't put quotes around the values. Save the file.

> **Keep `config.env` private.** It contains your email password and API keys. Never email it, upload it, or commit it to GitHub. The included `.gitignore` already stops git from uploading it.

---

## Step 7: Test it

In the project folder run:

**Windows:** `py -3 ai_digest.py`
**Mac / Linux:** `python3 ai_digest.py`

It takes 2–10 minutes (Gemini's free tier is sometimes slow). You'll see lines such as `TechCrunch AI: 13 items`, `Hacker News: 30 items`, then `[gemini select] success ...`, `[gemini review] success ...` and finally `Sent to [...]`. Check your inbox (and the Spam folder the first time. If it's there, mark it **Not spam**).

**It sends only once per day.** Running it again the same day just prints `Already sent today`. Two options help while testing:

| Command | What it does |
|---|---|
| `py -3 ai_digest.py --dry-run` | Builds the digest and saves it as `preview.html` (open it in your browser). Sends no email and records nothing. `preview_items.json` shows each story next to the source text it was written from. |
| `py -3 ai_digest.py --force` | Sends the email even if one already went out today. |

---

## Step 8: Make it run automatically every day

Use **one** of the Windows options below, not several at once.

### Windows, option A (recommended): after startup, wake from sleep and unlock
1. Double-click `install_task.bat` in the project folder.
2. A window says `Installed the scheduled task 'AI_Daily_Digest'`. Press a key to close it.

That's all. Windows now starts the digest by itself:
- 2 minutes after you sign in (after a restart),
- 1 minute after the PC wakes from sleep or hibernate,
- 1 minute after you unlock it,
- and once an hour as a catch-up, for example when the internet was down earlier.

So it also works if you never shut the PC down and only put it to sleep. Each start first checks whether today's digest was already sent and stops at once if it was, so you get one email per day. Good to know:
- **Nothing is sent before 5 AM.** If you are still working after midnight, the digest waits for the morning.
- **It waits for the internet.** After a wake it waits up to 10 minutes for the connection, then tries again at the next hourly check.
- **No window appears.** It runs in the background.
- **If you move the project folder,** double-click `install_task.bat` again.
- **To remove it,** open a Command Prompt and run `schtasks /delete /tn AI_Daily_Digest /f`.

### Windows, option B: only when the computer starts
1. Right-click `run_startup.bat`, choose **Create shortcut**.
2. Press `Win + R`, type `shell:startup`, press Enter. A folder opens.
3. Move the shortcut into that folder.

Every time you log in, it waits 3 minutes (so Wi-Fi can connect) and then sends the digest, once per day at most. A small black window appears during the run. That's normal. It does **not** run when the PC only wakes from sleep, so on days without a restart you get no email.

### Windows, option C: at a fixed time (e.g. 8:00 AM)
1. Press `Win`, type **Task Scheduler**, open it.
2. Click **Create Basic Task…** and name it `AI Digest`.
3. Trigger: **Daily**, then pick a time.
4. Action: **Start a program**, then **Browse** to `run.bat` in the project folder.
5. **Important:** in the same screen, set **Start in (optional)** to the project folder path, e.g. `C:\AI-Digest`.
6. Finish. Then open the task's **Properties**, go to the **Settings** tab, and tick **"Run task as soon as possible after a scheduled start is missed"** so it still runs if the PC was off or asleep at that time.

### Mac / Linux: cron
Run `crontab -e` and add (adjust the path and time):
```
0 8 * * * cd /path/to/AI-Digest && /usr/bin/python3 ai_digest.py >> bat_run.log 2>&1
```
This runs daily at 08:00. The computer must be on and awake at that time.

---

## Checking that it's working

- **`last_run.log`**: a line for every run, showing how many items each source returned and whether the email was sent. Lines marked `[launcher]` come from the scheduled task of option A.
- **`bat_run.log`**: full output, including any crash messages, when started from the `.bat` files or the scheduled task.
- **`last_sent.txt`**: the date of the last successful send.
- **`py -3 run_auto.pyw --check`** (option A): shows what the scheduled task would decide right now (already sent, too early, internet available) without sending anything.
- **`digest_state.json`**: the script's memory of which stories it already sent (kept for 7 days). Delete it if you ever want a completely fresh start.

---

## Troubleshooting

| Problem | Fix |
|---|---|
| `'py' is not recognized` | Python isn't installed or wasn't added to PATH. Reinstall from python.org and tick **Add python.exe to PATH**. If you installed Python from the Microsoft Store, edit `run.bat` / `run_startup.bat` and replace `py -3` with `python`. |
| `ModuleNotFoundError: No module named 'requests'` | Redo Step 3. |
| `Missing ...config.env` | The file must be named exactly `config.env` (not `config.env.txt`) and be in the same folder as `ai_digest.py`. |
| `KeyError: 'GMAIL_SENDER'` (or another name) | That line is missing or misspelled in `config.env`. |
| `SMTPAuthenticationError` / `Username and Password not accepted` | You used your normal Gmail password, or the App Password was typed wrong. Create a new App Password (Step 4). `GMAIL_SENDER` must be the same account the App Password was created on. |
| Email arrives but says **"Heuristic mode"** at the bottom | Gemini failed that day (busy servers or a wrong key). Check `last_run.log` for `[gemini ...]` lines. `HTTP 400`/`403` means the key is wrong; `429`/`503` means Google was busy and it usually fixes itself. Adding `ANTHROPIC_API_KEY` gives a backup. |
| No email at all, nothing new in `last_run.log` | The scheduled task didn't run. For option A, double-click `install_task.bat` again and run `py -3 run_auto.pyw --check`. For option B, check the shortcut is in `shell:startup`. For option C, check **Start in** is set, and look at the task's **History** tab. |
| A source always shows `0 items` | Normal for blogs and newsletters that post rarely. Only posts since the previous run are included (at least the last 30 hours). `HTTP 404` or `error:` lines mean that feed's address changed. Update or delete it in the `FEEDS` list inside `ai_digest.py`. |
| The email is shorter than usual | Normal on slow news days, or when most of the day's news was already in an earlier email. The script never pads the list. |
| Two emails on the same day | Two Windows options are active together. Keep one: with option A, remove the `run_startup.bat` shortcut from `shell:startup` and delete any task you made by hand in Task Scheduler. |
| Email lands in Spam | Mark it **Not spam** once, or add the sender to your contacts. |

---

## Customizing

All in `ai_digest.py`:
- **News sources:** edit the `FEEDS` list. Each line is a display name, the feed URL, the kind of source, the most items to take from it, and whether to keep only AI-related items (use `True` for general tech or business feeds).
- **What the AI keeps or drops, number of stories, writing style, what the reader cares about:** edit the text in `build_prompt()`.
- **Section names:** edit `SECTIONS` (and the matching colors in `_COLORS`).
- **How many research papers are considered:** `MAX_PAPERS`.
- **How long sent stories are remembered:** `HISTORY_DAYS`.
- **Which Gemini models are tried, and in what order:** `GEMINI_MODELS`.
- **Email subject:** edit `msg["Subject"]` in `send_email()`.

In `run_auto.pyw` (Windows option A):
- **Earliest hour an email may go out:** `EARLIEST_HOUR` (default `5`).
- **How long it waits for the internet after a wake:** `NET_TRIES` (each try is 10 seconds).

---

## Files

| File | Purpose |
|---|---|
| `ai_digest.py` | The program |
| `config.env.example` | Template for your settings; copy it to `config.env` |
| `requirements.txt` | Python packages to install |
| `install_task.bat` | Windows: double-click to set up the automatic daily run (startup, wake from sleep, unlock) |
| `install_task.ps1` | The installer that `install_task.bat` starts |
| `run_auto.pyw` | Windows: the background launcher the scheduled task starts; checks the date, the time and the internet, then runs the program |
| `run.bat` | Windows: run once (for a hand-made Task Scheduler task) |
| `run_startup.bat` | Windows: waits 3 minutes, then runs (for the Startup folder) |
| `.gitignore` | Keeps `config.env`, log files and the script's memory file out of GitHub |
