<p align="center"><img src="logo.svg" width="96" alt="Morning Paper logo"></p>

# Morning Paper

Morning Paper makes one EPUB newspaper each morning from articles that Claude picks for you. Your e-reader gets the paper through KOReader, with no cable and no cloud account.

![The front page of a sample edition](docs/front-page.jpg)

Based on [jstriblet/kobo-morning-paper](https://github.com/jstriblet/kobo-morning-paper) (MIT). That project makes the EPUB. This project adds the curation, the feeds for KOReader's News Downloader, the phone reader and the Telegram bot.

## Architecture

The orange arrows are the feedback: what you read and rated, and what the paper already had, go into the next run. They change the picks, and an article you rated, or finished on the phone, leaves the paper the next day.

```mermaid
flowchart TD
	gh["main on GitHub"]
	tg["Telegram"]

	subgraph jobs["Jobs"]
		deploy["deploy.sh<br/>every 5 min"]
		bot["bot.py"]
		timer["Daily timer"]
		run["run.sh<br/>+ your settings"]
		claude["Claude CLI<br/>web search"]
		hidden["hidden.py<br/>rated or finished"]
		build["Build container<br/>fetch, EPUB"]
	end

	subgraph serve["Web"]
		www["www/<br/>editions, feeds"]
		caddy["paper-web<br/>Caddy"]
	end

	subgraph devices["Read"]
		kindle["E-reader<br/>KOReader"]
		phone["Phone<br/>web app"]
	end

	subgraph back["Return"]
		dav["paper-dav<br/>WebDAV"]
		log["Caddy's<br/>reading log"]
		data["data/"]
	end

	gh --> deploy
	tg --> bot
	deploy --> run
	deploy --> bot
	timer --> run
	bot -- "/now" --> run
	run --> claude
	claude -- "picks" --> build
	run --> hidden
	hidden -- "hidden.json" --> build
	build -- "edition" --> www
	bot -- "shared<br/>links" --> www
	www --> caddy
	caddy --> kindle
	caddy --> phone
	kindle == "statistics,<br/>ratings" ==> dav
	phone == "sessions,<br/>ratings" ==> log
	dav ==> data
	log ==> data
	build == "articles" ==> data
	data == "reading, ratings,<br/>picked before" ==> run
	data == "ratings,<br/>phone reading" ==> hidden

	linkStyle 15,16,17,18,19,20,21 stroke:#e07b00,stroke-width:3px
```

Everything except the two devices, Telegram and GitHub runs on your server. `paper-web`, `paper-dav` and the build run in Docker, and systemd starts the rest. Claude runs in a container when you set `CLAUDE_CONTAINER`, and on the host when you don't. `hidden.py` runs on the host right before the build and writes `data/hidden.json`. It uses your ratings and the phone log, and the e-reader's page statistics only for editions made before **This week**. The build container has `fetch.py`, `frontpage.py`, `week.py` and the upstream EPUB build. All traffic from the e-reader and the phone goes through Caddy: News Downloader gets the feeds and editions, and the statistics sync and the rating plugin upload to `paper-dav`. Caddy writes the phone's reading sessions and ratings to its log.

The bot and the automatic update are optional. The bot starts a run when you send `/now`, and puts the links you send straight in the Shared feed, without Claude. With `INTERESTS=instagram`, Instagram posts go to your interests instead. `deploy.sh` waits while a paper is being made, and restarts the bot or the containers only when their files changed.

## How a daily run works

`run.sh` runs once a day at 05:15 server time from `morning-paper.timer`. The `/now` command of the Telegram bot also starts it.

```mermaid
flowchart TD
	start(["05:15 or /now"]) --> feeds["feeds.py<br/>gets your feeds"]
	feeds --> curate["curate.sh<br/>asks Claude"]
	topics[/"Topics, essays,<br/>taste subjects,<br/>picked before"/] --> curate
	curate --> answer{"Any<br/>answer?"}
	answer -- "yes" --> seen{"Picked on an<br/>earlier day?"}
	answer -- "no" --> queue["Queue"]
	seen -- "no" --> queue
	seen -- "yes" --> drop["Dropped, a<br/>spare fills in"]
	drop --> queue
	queue --> hidden["hidden.py lists<br/>rated, finished"]
	hidden --> fetch["fetch.py<br/>next article"]
	fetch --> ok{"Fetched, free,<br/>long enough,<br/>not too old?"}
	ok -- "no" --> retry["One more Claude call,<br/>or else a spare"]
	retry --> fetch
	ok -- "yes" --> store["Stored with<br/>top comments"]
	store --> fresh{"New, or picked<br/>again today?"}
	fresh -- "yes" --> front["Front page<br/>and first"]
	fresh -- "no" --> hide{"On the list,<br/>not from today?"}
	hide -- "no" --> earlier["Earlier<br/>this week"]
	hide -- "yes" --> gone["frontpage.py<br/>leaves it out"]
	front --> week["week.py<br/>This week page"]
	earlier --> week
	week --> epub["EPUB and<br/>paper feed"]
	epub --> pages["reader.py<br/>phone pages"]
	pages --> devices["E-reader<br/>and phone"]
	devices == "reading,<br/>ratings" ==> next(["Next run"])
	store == "picked<br/>before" ==> next

	linkStyle 25,26 stroke:#e07b00,stroke-width:3px
```

If Claude fails or gives only repeats, the run goes on with what's in the queue, which is usually nothing. The paper then has the stored articles of the last 7 days that aren't on `hidden.py`'s list, under a line that says nothing is new. A pick that can't be used gets one more Claude call and then a spare, and if both come up empty it leaves a gap. An article rejected as short, old or paid counts as picked before, but one that couldn't be fetched can come back. If nothing at all is left to show, or the build fails, `run.sh` stops and publishes nothing.

`week.py` makes **This week**, a list of every article in the edition with small photos, which it keeps in `data/thumbs`. The contents have the front page, This week and the new articles, and KOReader shows the earlier ones closed under the last entry. If This week fails, the edition comes out without it.

Each run does these steps:

1. `feeds.py` downloads the feeds in `feeds.txt` to `www/feeds/1.xml` to `www/feeds/6.xml`. It removes paid posts: Substack previews, and posts where the publisher put its own paywall in the text.
2. `curate.sh` sends your topics, a list of new essays (`essays.py`) and what your taste scores come down to (`taste.py`: general subjects and limits) to the Claude CLI. Your topics set how many articles you get, and Claude adds 4 that are like your reading, each on a different subject. It picks essays from the list first and searches the web for the rest. It also gets the titles and URLs of earlier picks (14 days, or 90 for essays), and it's told not to give the same article, story or argument again unless something major has changed. If an old URL comes back anyway, `picked.py` drops it, and it does the same with a feed post or shared link you've already read or rated. Articles from the same day (in `PAPER_TZ`) don't count. Run `/now` again and Claude can pick them once more, so you still get a full edition. Only the ones that failed the checks today stay out.
3. Claude returns each URL with a section name, for example `Malaysia`, most important first, plus 3 spares (and up to 2 more for Interests, which can't replace anything else). `picked.py` writes the URLs to `data/queue.txt`, the spares to `data/spares.txt`, and the sections and the order to `data/topics.tsv`.
4. The upstream build fetches each URL, extracts the text, and makes an EPUB. `fetch.py` checks each article as it arrives. It does this once before the build (`frontpage.py check`). If one can't be fetched, or is too short, too old or behind a paywall, `curate.sh retry` asks Claude once more, only for those places. Claude gets the empty sections, the links that failed, the titles in the paper and the writers and sites your ratings ruled out, but not your topics or chat labels. It has 8 minutes, and after 25 minutes of a run the call is skipped. Its answers go through the same checks, and if a place is still empty, the build tries the link again and then takes a spare. Claude is told not to repeat a story that's already in the paper, but the code can't check that. Nothing here connects to your home network: a name without a dot, or one that resolves to a private, loopback, link-local or Tailscale address, is refused, also after a redirect. That covers the photos and the comments too. Run `python3 test_retry.py` after you change any of this. The limits come from `sections.txt`. A page counts as paid when it says so (`isAccessibleForFree`), or when its text asks you to join or log in to keep reading. Articles leave the paper 7 days after publication, and essays 7 days after they arrive. `frontpage.py` runs this build and gives it a text front page in black, in place of the upstream front page of images with gray text. The lead story is the one that Claude put first in the newest curation. The other stories are in sections, and a story without a section goes into **More reads**. Only new articles get a place there, and a new article is one fetched after the newest edition in `www/editions/` came out. An article from earlier today that this run picked again is new too, so a second run on the same day has a complete front page. They come first in the contents and in the reading order. Other articles you already got this week, including any from today that weren't picked again, stay in the paper after them, marked **Earlier this week**, until you rate or finish them. After the front page, `week.py` adds **This week**: every article in the edition, one per row, with a small photo, a short description, the section, the site, the date and the reading time. The contents list the front page, **This week** and the new articles. The earlier ones sit folded under the last of these, because KOReader takes its chapter titles and page counts from the contents. If **This week** can't be built, they get their own heading in the contents instead. If nothing is new, the front page says so and shows the earlier stories. Each article ends with its top 3 reader comments, under their own heading, and the rating links. Upstream's list of the other articles is taken out. `comments.py` gets them from the Substack API (most liked first) or from a WordPress page (in page order), and leaves them out on any other site. The photos are grayscale and show the full image, with no crop. If the text front page fails, the EPUB gets the upstream front page.
5. `run.sh` copies the EPUB to `www/editions/` and writes `www/feeds/paper.xml`, a feed of the 7 newest editions.
6. `reader.py` turns each edition into web pages in `www/read/`, for a phone browser.

### When an article leaves the paper

An article you rated or finished is gone from the next day's paper. Until then it stays, so `/now` on the same day still shows everything you had that morning. If you undo a rating, the article comes back the next day while it's still in its 7 days, unless you also finished it. `hidden.py` makes the list in `data/hidden.json` right before the build, and the stored article stays on the server, so your ratings and reading still shape the picks.

Finishing is harder to detect than a rating, so the rule prefers to miss one:

- On the phone, you reached the rating buttons and spent at least half of the normal reading time (200 words a minute). The first minute of each visit doesn't count, because an open page that nobody touches adds up to a minute.
- On the e-reader, this works only for editions made before **This week** existed. Newer editions have no list of links between the articles, so the page numbers alone can't show safely which one you read. Rate those to make them leave. For the old editions, you opened the article with a link on the front page, and at least 80% of its lines were on pages that you kept open for at least half of their normal reading time, in one go. Every edition with the article counts, but reading the same half twice is still half.

An article always stays until you rate it if it shares its title with another stored article. The same goes for an article under 2 pages long when only the e-reader saw it. If the statistics, the log or the ratings can't be read, that source hides nothing and the paper still comes out. When nothing at all is left to show, there's no edition that day and `run.sh` stops with an error.

### How reading and ratings change the picks

Every article you read or rate gets points, the same for a shared link, a feed post and a paper article. Who chose it makes no difference.

| What you did | Points |
|---|---|
| Opened it and left early | 0 |
| Read about a quarter (20% or more) | +1 |
| Read most of it (80% or more) | +3 in place of the +1 |
| Rated it Bad | -3, and the reading doesn't count |
| Rated it Good | +2 on top of the reading, or +5 if the reading is unknown |
| Rated it Great | +4 on top of the reading, or +7 if the reading is unknown |

An article you never opened or rated isn't neutral, it's unknown, so it has no score. Points fade by half every 30 days, the reading from the day you read the newest quarter of it (a short look later changes nothing) and the rating from the day you rated it. `ratings.py` merges the taps from the phone and the e-reader, and the newest tap on an article wins. Old Like and Dislike taps count as Good and Bad. `taste.py` adds the reading. Up to 30 articles above 0 and 30 below count for the paper, at most 5 of each from one writer or site, and no points older than 90 days.

Reading counts by how much of the article you saw, and time matters only as a minimum. A feed post or a shared link is a separate book in KOReader, so its page numbers give the part directly. A page counts after 15 seconds and at least 2 pages must count (or 1, when it's less than 20% of the post), which means a page left open adds nothing after its first 15 seconds. On the phone, the part can't be larger than your active time allows at twice the normal reading speed. For the paper on the e-reader, the rules under **When an article leaves the paper** apply, and when they can't tell which article you read, your reading stays unknown. So on the e-reader, rate the paper's articles. In editions with **This week** only a rating counts, and a Good or Great there assumes you read most of it (the +3). The row still says the reading is unknown. If the server did measure a small part, that stands. If any reading source can't be read that day, nothing is assumed.

`python3 taste.py rows` prints the scores as JSON lines (`taste.rows()` in code), one row for each article with a rating or with reading that could be measured: `key` (the URL without tracking), `title`, `source`, `section`, `origin` (shared, feed or paper), `part`, `rating`, `points`, `score` (the points after the fading), `date`, `at` (the newest date that gives points), `read_at`, `rated_at` and `assumed`. The rows are computed again each time and nothing is stored, so a rerun with the same data gives the same rows. `python3 taste.py origins` shows how many articles from each origin you read and rated.

With fewer than 5 ratings, a Bad only breaks ties, and so does any rating of an article you were seen to leave before a quarter of it. A Bad counts 1 against its writer or site, a Good takes 1 off and a Great takes 2 off. From 5 ratings on, a writer or site at 2 or more gets at most one article, and Claude is told to keep some sites the paper hasn't had lately in the mix. At 4 or more, it gets none, whatever the total. Your topics and their numbers in `my-prompt.txt` always come first. If you never read or rate anything, there's no MY TASTE and there are no **Your reading** picks.

The call that picks the articles opens web pages, so it never sees what you read. `subjects.py` first sends the titles, with the score and what you did, to a separate Claude call without tools. A title that's a URL stays out even there. That call answers with general subjects ("Old harbor towns and the sea"), and, once 3 articles rated Bad have something in common, with what to give less of. The code drops any subject that fails the checks used for Interests, contains a word from `interests-block.txt`, or repeats part of a title. Only the rest goes to the web call, as MY TASTE, along with the limits. A limit names a writer or site only if the paper or one of your feeds has had it. A site that's only in your shared links is never sent, so it can't have a limit either. If the subjects fail, the limits still apply and there are no **Your reading** picks that day.

When `CLAUDE_CODE_OAUTH_TOKEN` is set, Claude also runs with an empty configuration folder, since Claude Code otherwise puts your account's email in its context.

### The Friday khutbah

On a Friday (by `PAPER_TZ`), the Islam section is the Selangor Friday khutbah in Malay, from JAIS. Right after the curation, `khutbah.py` asks the site's open WordPress media API for that day's full Malay PDF in Rumi script (`04.12.2026-RUMI-<title>.pdf`, not the `JAWI` one or a short `S-` version). If it isn't there, the full English PDF is used. It turns the PDF into an article without the Arabic text, page headers and footnotes, and stores it as section `Islam`, with `JAIS` as the writer in the list of earlier picks that Claude gets. It also takes any Islam pick that Claude made out of the queue, the spares and the places for the retry. A second run on the same day uses the stored copy. A text of fewer than 200 words (a scan, or a new layout) is not stored. If the PDF isn't there yet or the site is down, the paper comes out without an Islam article. The JAIS server sends the wrong intermediate certificate, so `jais-intermediate.pem` holds the right one: the check of the certificate stays on. If JAIS moves to another certificate authority, replace that file with the issuer named in the new certificate. Run `python3 test_khutbah.py` after you change any of this.

### Interests from your chats or Instagram (optional)

The paper can get up to 5 extra articles on things you've been curious about. The topics come from your T3 Code chats, or from the posts you liked or saved on Instagram or shared with the bot, one or the other. They get the section name **Interests**, they have no age limit, and they don't count toward the paper's limit of 12. Claude spreads them over your topics, at most 2 on any one, and looks for essays, reported features and explainers by a named writer. On a day when it finds nothing good, it gives fewer, or none. This is off until you turn it on.

#### From your chats

Your chats never go to the Claude call that picks the articles. That call opens web pages, and a page could try to talk it into sending text somewhere. So the work is split in two:

1. `interests.py make` reads the last 14 days of T3 Code's database on that machine, read-only. It keeps only messages you typed yourself, in main threads, and at most the newest 1,500. It drops messages that mention a password or a key, cuts out pasted text, code, links, email addresses and long numbers, shortens each message to 300 characters, and sends them to a Claude call without tools, settings or saved sessions. Claude answers with 5 to 8 topics such as "How tides shaped old harbor towns". It's told to leave out people, employers, health, money, dating and the places you go.
2. The code checks each topic (length, plain letters, no links, at most 4 digits, not a sentence about you) and drops the rest. `curate.sh` gives the topics, and nothing else from your chats, to the call with web access. That call also runs with `--safe-mode`, so the web pages it reads never share a context with your `CLAUDE.md` or Claude's memory.

Claude can still misjudge a topic, so look at them now and then: `cat data/interests/*.txt`. The topics do end up in web searches. To veto one, copy `interests-block.txt.example` to `interests-block.txt` and add a word from it. Any topic with that word is dropped at the next build. The check is literal, so "piano" won't stop a topic about pianists (use "pian").

To turn it on, set `INTERESTS=chats` in `.env`. The older `CHAT_INTERESTS=on` means the same and counts only while `INTERESTS` is empty. If the server has T3 Code too, the first build of each day makes fresh topics from its chats.

Another machine can send its own topics over SSH. Only the topics cross the network, and they count for 7 days, so the machine can be off when the paper is built. On that machine, clone this repository, then run this once by hand (change `tower` and `wsl`):

```sh
./interests.py make | ssh tower morning-paper/interests.py save wsl
```

To repeat it daily, copy `interests-push.service` and `interests-push.timer` to `~/.config/systemd/user/`. The service expects the clone in `~/morning-paper` and a key that logs in without a password. Edit the two names in it, then run `systemctl --user daemon-reload && systemctl --user enable --now interests-push.timer`.

T3 Code can change its database at any time. If it does, or if Claude fails, `interests.py` prints only the type of the error and keeps the older topics until they're 7 days old. After that the paper comes out without the section.

#### From Instagram

`instagram.py` reads Meta's "Download your information" export. Ask for only your likes and saved posts, in JSON or HTML. Pick JSON if you can, because an HTML page with no posts looks like a broken one. Then put the zips (or the unpacked folders) on the server, in a folder outside the clone, and rename each one only when the copy is complete, because an unfinished zip is skipped:

```sh
ssh tower 'mkdir -pm 700 paper-instagram'
scp saves.zip tower:paper-instagram/saves.zip.part && ssh tower 'cd paper-instagram && mv saves.zip.part saves.zip'
```

Meta can also send the export to Google Drive, and the server then copies it before each paper. You need an [rclone](https://rclone.org/drive/) remote for that Drive. Set `INSTAGRAM_DRIVE` in `.env` to the remote, such as `paperdrive:`, and `RCLONE_CONFIG` to its config file. Only the pages with liked and saved posts are copied, since a full export also has your messages and logins. The copies are deleted from the server after 40 days. The export itself stays on Drive unless you set `INSTAGRAM_DRIVE_DELETE=on`. Then its folder goes to Drive's trash, but only when it's a day old, the copy has the same bytes and can be read, and the folder has nothing except likes and saved items. The liked comments, saved music and saved collections in it go to the trash without a copy. A full export is never deleted, and neither is one without a page of liked or saved posts. The remote needs the `drive` scope for this, which lets rclone change that whole Drive. If the copy fails, the paper uses what it already has.

Set `INTERESTS=instagram` in `.env`. Exports can overlap, and the same post counts once. A save weighs as much as five likes, a post loses half its weight every 14 days, and posts older than 30 days don't count. When nothing in the folder is newer than that, the section stops until you add another export. Claude makes topics again only when the posts that count have changed.

Other people wrote the captions, and a lot of what you like and save is private, so there's one more step than with chats. Only the captions and hashtags are read, with @names, the account's own username, links and long numbers taken out. They go to a Claude call that has no tools. It's told to keep topics broad when there are few posts, and the code never takes more topics than there are posts. The topics get the same checks in code, and then a second call without tools sees the topics alone and drops any that are private, name someone, point to a single post or look like an instruction. If that call fails, the older topics stay until they're 7 days old. The paper needs no Instagram login, and it downloads nothing from a post unless you turn on speech (below).

Bad zips are skipped and the build log has one line for each. If you stop using chats, turn off `interests-push.timer` on your other machines too. They'd keep making topics that nobody reads.

Run `python3 test_instagram.py` after you change this.

#### Speech from reels (optional)

Many reels say more than their caption does, and some have no caption at all. With `INSTAGRAM_SPEECH=on` in `.env`, the paper also reads what's said in the reels among your top 400 posts. It's off by default.

The build doesn't do the transcribing itself, because the first batch can take a couple of hours. It writes the reels that have no transcript yet to `~/paper-speech/queue.txt`, a folder only your user can open, and then uses whatever transcripts are already there. `speech.timer` runs `speech.sh` once an hour. That script builds the `paper-speech` Docker image (yt-dlp, faster-whisper and its small model, about 1.7 GB on disk) and runs `speech.py` inside it, with only the speech folder mounted. For each reel it downloads the audio from the public page, with no login and no cookies, transcribes it on the server and deletes the audio straight away. Nothing goes to an outside service. It waits 5 seconds between reels and stops after 50 minutes, so new reels are ready by the next day's build.

Each post is transcribed once, and its file goes after 40 days. A reel that fails gets one more try a day, three at most. When two new reels in a row fail, that looks like Instagram blocking the server, so the run stops and the next 24 hours are skipped. A reel that failed before doesn't count, since it may just be deleted or private. The log has counts and error types only, never a link.

A transcript gets the same cleanup as a caption (no @names, username, links or long numbers), is cut to 500 characters and goes on the end of the post's line. Claude is told that speech often tells the speaker's own story and to take only the general subject from it. The check call runs as before, and Claude makes new topics when a new transcript arrives. If anything in this step fails, the topics come from the descriptions alone.

To turn it on, set `INSTAGRAM_SPEECH=on`, copy `speech.service` and `speech.timer` to `~/.config/systemd/user/`, then run `systemctl --user daemon-reload && systemctl --user enable --now speech.timer`. To take it all out again, run `systemctl --user disable --now speech.timer`, `docker rmi paper-speech` and `rm -r ~/paper-speech`.

Run `python3 test_speech.py` after you change this.

#### From posts you share with the bot

With `INTERESTS=instagram`, you can share an Instagram reel or post to the [Telegram bot](#use-the-telegram-bot) and it counts as one of the posts above, even if you have no export. With any other setting the link goes to the Shared feed. The bot reads the setting when it starts, so run `systemctl --user restart paper-bot.service` after you change it. A share weighs as much as two saves. It fades and drops out after 30 days like the rest, and sharing a post again restarts its clock.

The bot only stores the link of a post, in `~/paper-shares`, a folder that only your user can open. The link doesn't go to the Shared feed or the log. At the next build `shares.py` opens the post's public page without a login, reads the description, hashtags and username, and the description goes through the same two Claude calls. It never downloads the video or follows a redirect.

When a page can't be read, the next day's first build tries again, and after 10 days it gives up on that link. Posts from private accounts always end up there. So will every post if Instagram changes its pages, and then the build log keeps saying `shares: 3 without a description`. Files are deleted after 40 days, also when Interests is off. The log never names a post.

TikTok links go to the Shared feed for now. The code can read them, but in December 2026 TikTok started to answer my server with a bot check instead of the video page. `TAKE_TIKTOK` in `shares.py` turns them on.

Run `python3 test_shares.py` after you change this.

#### For both

The section name Interests is reserved, also when this is off. If your own topics use it, rename them.

Run `python3 test_interests.py` after you change any of this.

The `paper-web` container serves `www/` behind a password. One News Downloader sync in KOReader gets the new edition, your feeds and the links that you shared.

### What is this project and what is upstream

`run.sh` clones [jstriblet/kobo-morning-paper](https://github.com/jstriblet/kobo-morning-paper) into `upstream/` at a fixed commit. The upstream code does not change here. It runs in a Docker container that has `upstream/` as a read-only folder.

## What you need

- A Linux server with Docker, Docker Compose, `git`, `python3` and `flock`. `sqlite3` is optional. It reads your KOReader reading statistics.
- An e-reader with [KOReader](https://koreader.rocks): a Kindle, a Kobo or another reader that KOReader supports.
- The [Claude Code CLI](https://docs.anthropic.com/en/docs/claude-code), recent enough to have `--safe-mode` (2.1.296 works) and logged in with a token or `claude login`, because `curate.sh` ignores your Claude settings, and a Claude subscription, for the curation. Without it, the paper is empty.
- A way for the reader to reach the server, for example a reverse proxy with HTTPS or a Tailscale network. `paper-web` listens only on `127.0.0.1:8092`.
- Optional: a Telegram bot, to send article links from your phone to the e-reader.

## Set up the server

1. Clone the repository to `~/morning-paper`. The systemd units use this path.

	```sh
	git clone https://github.com/haziqhilmismail/morning-paper ~/morning-paper
	cd ~/morning-paper
	```

2. Make your own copies of the settings files.

	```sh
	for f in .env feeds.txt essays.txt sections.txt my-prompt.txt config.json Caddyfile; do cp "$f.example" "$f"; done
	chmod 600 .env
	```

3. Edit `.env`. Set `PAPER_URL` to the address where your reader reaches `paper-web`. Set `PAPER_TZ` to your time zone. Set `CLAUDE_CODE_OAUTH_TOKEN` to a token from `claude setup-token`.
4. Write your topics in `my-prompt.txt`. Put up to 6 feeds in `feeds.txt`, and the writers you like in `essays.txt`. `sections.txt` holds the age and length limits for each section.
5. Make a password hash for the web server, and paste it into `Caddyfile` in place of `<paste-the-hash-here>`.

	```sh
	docker run --rm caddy:2.11.6-alpine caddy hash-password --plaintext 'your-password'
	```

6. Optional: download the fonts for the masthead. Without them, the build uses a plain font.

	```sh
	mkdir -p data/fonts && cd data/fonts
	curl -LO https://github.com/google/fonts/raw/main/ofl/unifrakturmaguntia/UnifrakturMaguntia-Book.ttf
	curl -LO https://github.com/google/fonts/raw/main/ofl/ptserif/PT_Serif-Web-Bold.ttf
	curl -LO https://github.com/google/fonts/raw/main/ofl/ptserif/PT_Serif-Web-Regular.ttf
	cd ../..
	```

7. Start the web server and the WebDAV server.

	```sh
	docker compose up -d
	```

8. Make the first paper. The first run clones the upstream build into `upstream/` and builds the `morning-paper` Docker image. It takes about 5 to 10 minutes.

	```sh
	./run.sh
	```

	The last line is `published <date and time>`.

9. Install the daily timer.

	```sh
	mkdir -p ~/.config/systemd/user
	cp morning-paper.service morning-paper.timer ~/.config/systemd/user/
	systemctl --user daemon-reload
	systemctl --user enable --now morning-paper.timer
	sudo loginctl enable-linger "$USER"
	```

	`enable-linger` keeps the timer active when you are not logged in. The timer runs at 05:15 server time. If your server uses another time zone than `PAPER_TZ`, add the `PAPER_TZ` value to the `OnCalendar` line, for example `*-*-* 05:15:00 Asia/Kuala_Lumpur`.

## Set up KOReader

Do these steps on the e-reader. Use the user name and the password from your `Caddyfile`. In the examples, `https://paper.example.com` is the address where your reader reaches `paper-web`.

1. Copy `koreader/feed_config.lua.example` to `koreader/feed_config.lua`. Replace the address, the user name and the password.
2. Open ☰, then **News downloader**, then **Settings**, then **Set download folder**. Choose a folder, for example `Feeds`.
3. Put `feed_config.lua` in that folder. You can use a USB cable, or KOReader **Cloud storage** (step 1 of the next section). KOReader shows only book files, so give the file a `.txt` name on the server, download it, and rename it to `feed_config.lua`. To see the renamed file, turn on **Show unsupported files** in the file browser settings.
4. Each morning, open ☰, then **News downloader**, then **Sync news feeds**.

One sync gets the new edition, the 6 feed slots and the Shared feed. Each feed gets a folder with the feed's own title, and the editions go to `Morning Paper`. The file lists fixed URLs, so you do not copy it again when you change `feeds.txt`. KOReader never deletes the editions and posts that it downloaded.

### Optional: send your reading statistics

The curation uses what you read to pick 4 articles. It counts feed posts and shared links (paper articles only from older editions, see [above](#how-reading-and-ratings-change-the-picks)), and it ignores books, so a novel (or somebody else's) doesn't change your paper.

KOReader's statistics don't say where a file came from. A book without an author counts as a feed post or a shared link only if one of your feeds or Telegram links had its title, and only when no other article has the same one. For the paper, `reading.py` recognizes the edition by its file hash and estimates where each article is from its number of lines.

1. Open ☰, then **Cloud storage**, then **Add new cloud storage**, then **WebDAV**. Enter `https://paper.example.com/dav` with your user name and password.
2. Open **Tools**, then **Reading statistics**, then **Settings**, then **Cloud sync**. Select the WebDAV storage and its top folder.
3. Tap **Synchronize now**. The server stores the file at `data/koreader/statistics.sqlite3`.

### Optional: rate articles on the e-reader

Every article, feed post and shared link ends with `[ Bad ]`, `[ Good ]` and `[ Great ]`. KOReader needs a small plugin to handle those taps. Without it, a tap shows "Invalid or external link" and nothing else happens.

1. Set up the statistics sync above first. The plugin uses the same WebDAV server and login.
2. Connect the e-reader with a USB cable and copy the folder `koreader/paperrating.koplugin` into `koreader/plugins/` on the reader.
3. Restart KOReader.

To update the plugin, copy the folder again and restart KOReader. Version 1 knows only Bad and Good, and for Great it shows an "External link" window and saves nothing. Papers and posts already on the reader keep their Like and Dislike links, which still work as Good and Bad. Tap the same link again to undo a rating. The plugin keeps ratings on the reader and uploads them to `data/koreader/ratings.json` when there's a connection. If the server doesn't answer, the screen can freeze for a few seconds during an upload. If taps do nothing, check that **Ignore external links on tap** is off in KOReader's link settings.

## Read the paper on your phone

The reader is for your own network only. `paper-web` returns 404 for `/read/` when a request comes through a Cloudflare tunnel (it has a `Cf-Connecting-IP` header). Serve it on a name that only your LAN or Tailscale reaches, for example a reverse proxy on the server for `read.example.com` to `127.0.0.1:8092`. The reader has no password, because an iPhone home-screen app asks for it again on each start. The EPUB files, the feeds and WebDAV still need the password.

Open `https://read.example.com/read/` in the phone browser. The page lists the editions, newest first. Tap an edition to open its front page, and tap a story to read it.

The reader shows a progress bar on each article and opens it again where you stopped. The editions list shows how many articles of each edition you read to the end. The browser keeps this data.

Each reading session also goes to the server: when you leave an article or the app, the reader sends one request to `/read/log`. `paper-web` writes only requests to that address to `data/logs/reading.log`, with the time, the device address and the browser. `taste.py` works out from these sessions how much of each article you read. Send `/devices` to the Telegram bot to see the devices that you read on and give each one a name.

Each article ends with **Bad**, **Good** and **Great** buttons. Tap another button to change a rating, or the same one to undo it. Without a connection the rating waits in the browser and goes out the next time you open the reader. Ratings also go through `/read/log`, and the server counts only a POST that the browser marks as same-origin, so another website can't rate for you. Browsers send that mark only over HTTPS (or on localhost).

A banner asks you to install the reader as an app. On an iPhone, it tells you to tap **Share** and then **Add to Home Screen**, because Safari has no install prompt for websites. In Chrome and Edge, it shows an **Install** button. If you close the banner, it stays hidden for 7 days. Pages that you opened once also open without a connection.

## Check that it works

1. Run `systemctl --user list-timers morning-paper.timer`. The **NEXT** column shows the next run.
2. Run `curl -u reader:your-password http://127.0.0.1:8092/feeds/paper.xml`. The output lists one `<item>` for each edition.
3. Read `data/build.log`. Each article has a `stored:` line. An article that is too old has an `excluded stale` line.
4. If a run fails, read its output with `journalctl --user -u morning-paper.service`.

## Use the Telegram bot

The bot adds the links that you send it to the Shared feed, `www/feeds/shared.xml`. With `INTERESTS=instagram`, Instagram posts go [to your interests](#from-posts-you-share-with-the-bot) instead. The feed holds the 10 newest links. When you send link 11, the bot moves the oldest link to the archive. The bot fetches each article on the server and puts its text in the feed. Entry 7 of `feed_config.lua` reads it, and News Downloader saves each article in a `Shared` folder. The e-reader opens no other site. The links do not go into the paper.

The bot shows a menu with 3 buttons: **📋 Feed**, **🗄 Archive** and **🗞 Rebuild paper**. The feed and the archive list each link with buttons: **Archive** and **Delete** in the feed, and **Restore** in the archive. Each link shows its title (tap it to open the article), its site and the date that you added it. The commands `/list`, `/archived` and `/now` do the same as the menu.

**Archive** and **Delete** change only the feed. KOReader keeps the articles that it already downloaded.

1. Make a bot with [@BotFather](https://t.me/BotFather), and put its token in `PAPER_BOT_TOKEN` in `.env`.
2. Put your own chat id in `PAPER_BOT_CHAT_ID`. The bot ignores messages from other chats.
3. Install and start the service.

	```sh
	cp paper-bot.service ~/.config/systemd/user/
	systemctl --user daemon-reload
	systemctl --user enable --now paper-bot.service
	```

## Update the server automatically

This part is optional. `paper-deploy.timer` runs `deploy.sh` every 5 minutes. When `main` on GitHub has a new commit, the script updates your checkout and restarts only what changed: the Telegram bot for `bot.py` and the files it imports, the containers for `compose.yml`. It also updates the systemd units you installed, unless you edited your copy.

```sh
cp paper-deploy.service paper-deploy.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now paper-deploy.timer
```

The first run has no record of an earlier deploy, so it restarts everything once.

`deploy.sh` waits for the next tick while a paper is being made. It first checks that the Python and shell files in the new commit parse, and stays on the old commit if they don't. It also refuses to update if you have local edits to tracked files, local commits or another branch checked out. Untracked and ignored files are never touched. If a restart fails, it tries again every 5 minutes.

When a deploy fails, the bot sends you one message (if you set it up). The details are in `journalctl --user -u paper-deploy.service`. A failed `git fetch` only shows up there.

If something else on your server uses these files, put your own restarts in `deploy.local.sh` and make it executable. Git ignores it. It gets the changed file names on stdin, one per line, and a failure counts as a failed restart. Because restarts are retried, it has to be safe to run twice:

```sh
#!/bin/bash
if grep -qx 'feeds\.py'; then docker compose --project-directory ~/my-app up -d --force-recreate; fi
```

To go back to an older commit, stop the timer first, or the next tick moves you forward again. Run `./test_deploy.sh` after you change the script. It uses temporary clones and doesn't touch your server.

## Configuration reference

### Variables in `.env`

| Variable | Used by | Meaning |
|---|---|---|
| `PAPER_URL` | `run.sh` | The address where the e-reader reaches `paper-web`, for example `https://paper.example.com`. The Morning Paper feed needs full URLs. |
| `PAPER_TZ` | `run.sh`, `curate.sh` | IANA time zone for the masthead date and the 7-day window. The default is `UTC`. |
| `READING_SINCE` | `curate.sh` | Optional. The curation counts reading only from this date (`YYYY-MM-DD`). Use it when the reader had an earlier owner. |
| `CLAUDE_CODE_OAUTH_TOKEN` | `curate.sh`, `interests.py` | The token for the Claude CLI. |
| `CLAUDE_CONTAINER` | `curate.sh`, `interests.py` | The name of a running container that has the Claude CLI. If it is empty, `curate.sh` runs `claude` on the host. |
| `INTERESTS` | `interests.py` | Optional. `chats` or `instagram` adds the Interests section, with topics from there. Empty or `off` turns it off. |
| `INSTAGRAM_DRIVE`, `RCLONE_CONFIG` | `instagram.py` | Optional. The rclone remote with Meta's exports, and the rclone file that has it. |
| `INSTAGRAM_DRIVE_DELETE` | `instagram.py` | Optional. `on` moves copied exports to the trash of Drive. |
| `INSTAGRAM_SPEECH` | `interests.py`, `speech.sh` | Optional. `on` adds what is said in the reels to the Instagram topics. |
| `CHAT_INTERESTS` | `interests.py` | The older setting. `on` means `INTERESTS=chats`, and it counts only while `INTERESTS` is empty. |
| `PAPER_BOT_TOKEN` | `bot.py` | The Telegram bot token. |
| `PAPER_BOT_CHAT_ID` | `bot.py` | The only chat that the bot answers. |

### Files

| File | Tracked | Meaning |
|---|---|---|
| `my-prompt.txt` | No, copy the `.example` | Your topics in your own words. Lines that start with `#` are ignored. Write a number of articles after a topic to set its share. |
| `feeds.txt` | No, copy the `.example` | Up to 6 feeds, one `name url` line each. Line N goes to `www/feeds/N.xml`. |
| `essays.txt` | No, copy the `.example` | RSS feeds of essay writers, one `name url` line each. Claude picks from their new posts. `run.sh` copies the example when the file is missing. |
| `sections.txt` | No, copy the `.example` | The maximum age and the minimum length of an article for each section. `run.sh` copies the example when the file is missing. |
| `interests-block.txt` | No, optional | Words that an Interests topic must not contain. |
| `config.json` | No, copy the `.example` | Settings for the upstream build. See the [upstream README](https://github.com/jstriblet/kobo-morning-paper#readme). |
| `Caddyfile` | No, copy the `.example` | The web server: the password hash, the WebDAV route and the static files. |
| `koreader/feed_config.lua` | No, copy the `.example` | The News Downloader feed list for the reader. |
| `compose.yml` | Yes | The `paper-web` (Caddy) and `paper-dav` (rclone WebDAV) containers. `paper-dav` runs as user `1000:1000`. Change it if your user has another id. |
| `deploy.local.sh` | No, optional | Extra restarts after an automatic update. |
| `morning-paper.timer` | Yes | The daily run at 05:15 server time. To use another time zone, add it to `OnCalendar`. |

### Folders that the scripts make

| Folder | Content |
|---|---|
| `upstream/` | A clone of `jstriblet/kobo-morning-paper` at the tested commit. `run.sh` clones it when it is missing. |
| `data/` | The queue, the stored articles, `build.log`, the edition number, and the KOReader statistics in `data/koreader/`. |
| `www/` | The files that `paper-web` serves: `editions/`, `feeds/` and the phone reader in `read/`. |

## License

MIT. See [LICENSE](LICENSE). The EPUB build comes from [jstriblet/kobo-morning-paper](https://github.com/jstriblet/kobo-morning-paper), also under the MIT license.
