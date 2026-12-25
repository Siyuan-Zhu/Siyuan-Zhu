# Cloud clock

## What it does

A small Cloud Run job starts the daily workflow on GitHub. Cloud Scheduler runs it at 03:47 New York time, the hour the Mac used, and again at 04:20. The second run first checks whether a run of the workflow has started since 03:45 and does nothing if one has. When the edition is already out, a start finds it, ends in about a minute and pays for nothing. The job reads a GitHub token from the Secret Manager secret `github-dispatch-token`, which is created by hand. It prints one line (`dispatched 204`, `already started` or `failed <status>`) and never prints the token.

The Terraform here also defines the `git-readme-features-site-kept` bucket (private, versioned) and the `site-publish` service account that the GitHub environment `site-publish` uses through the existing workload identity pool.

It also makes a second place to look at the site from. The page's publisher runs on GitHub, and on some days GitHub gets no answer from the site. Then the publisher puts a list of paths and fingerprints into the private bucket `git-readme-features-site-look` and starts the job `site-look`, which checks the site and writes back one of three words: `equal`, `not equal` or `no answer`. The job's account can reach that bucket and nothing else, and what is in the bucket is deleted after two days. When `src/site_publish/look.py` changes, run the script again: the job answers only a list made by the same version of that file.

The second start covers a night that never started. It does not repeat a night that started and failed: the engine refuses a second try of the same code on the same day.

The engine's own job, `zeitgeist-engine`, is here too. It makes the whole edition in this project instead of on GitHub: it fetches main, reads the steps out of `.github/workflows/daily_zeitgeist.yml` and runs them. Its timer, `zeitgeist-engine-night`, is made paused, so nothing changes until the switch below.

## Set it up (David, once)

1. **Make the GitHub token.** On GitHub: Settings, Developer settings, Fine-grained tokens. Only this repository, with one permission: Actions, read and write. Put it in Secret Manager's web form as a new secret named `github-dispatch-token`. Never type a token into a command or a chat. Note the day it ends: on that day the clock stops starting the edition.
   Make a second token the same way for the engine, only for this repository, with two permissions: Contents, read and write, and Variables, read. Keep its page open: step 2 asks for it once, without showing it, and puts it into Secret Manager as `engine-github-token`. To put a newer one there, run the script with `NEW_ENGINE_TOKEN=yes` in front, then delete the old one on GitHub. The day it ends, the engine stops and GitHub makes the edition.
2. **Open Google Cloud Shell** and run:

```
git clone --depth 1 https://github.com/Siyuan-Zhu/Siyuan-Zhu && Siyuan-Zhu/deploy/cloud-clock/setup.sh
```

   Cloud Shell no longer brings Terraform. When the script says that it is missing, install it from [HashiCorp's page](https://developer.hashicorp.com/terraform/install) into `~/bin`, where the script looks for it, check its SHA-256 and run the script again. Version 1.9.8 worked on Dec 22, 2026. When the images are refused, the script prints the three rights that the build account needs.

3. **Read the plan and type yes.** The script stops by itself when the plan would delete something or change more of the existing GitHub provider than the one added attribute. Nobody else runs it. When a lost connection stops it in the middle, what is made stays: the script plans the rest and asks for your yes again, three times at most. In Cloud Shell it first writes the IPv4 addresses that Google names for its services into `/etc/hosts`, because Terraform cannot reach them over IPv6 from there and a single address can refuse.

4. **For the second place to look,** set three repository variables on GitHub: `SITE_LOOK_BUCKET` and `SITE_LOOK_JOB` with the values that the script prints at its end, and `SITE_SECOND_LOOK` with the word `on`.

5. **For the engine, give it its keys.** On GitHub: Settings, Environments, New environment, named `engine-keys`. Limit it to the branch `main` and name yourself as the reviewer before anything else, because this environment is what lets a run add a key. Do this before step 2. At its end the script asks for the workflow "Engine keys": start it once and approve it. It copies the four service keys into Secret Manager and shows none. Then the script runs the free check and prints `Ready` or the reason.

6. **For the music, the page and the link, give them their keys.** Run the workflow "Page keys" the same way. It uses the environment `site-publish`, which exists.

Running it again is safe. Terraform's state is kept in the private bucket `git-readme-features-terraform-state`.

## Move the night to the engine

Try it first, in Cloud Shell and by day, once that day's edition is out:

```
bash <(curl -fsSL https://raw.githubusercontent.com/Siyuan-Zhu/Siyuan-Zhu/main/deploy/cloud-clock/move.sh) prove
```

It runs the free check and a rehearsal, twice, and stops at the first thing that isn't good. A rehearsal is a whole paid night, about as dear as a real one, which stays inside the container and in a store of its own. It also makes that day's song, page and link here, once. Started again, it goes on where it stopped. After a repair, use the word `again` in place of `prove`. There are never more than three rehearsals in all, whatever is started from where: each takes a number in the private store before it may pay (`MOST` in `scripts/prepare_cloud_rehearsal.py`). A second window does nothing while the first is at work. The song, the page and the link wait until the page is chosen and `config/music_by_itself.txt` says `on`.

Then switch, between 5 in the morning and 2 at night in New York. It refuses without two good rehearsals:

```
bash <(curl -fsSL https://raw.githubusercontent.com/Siyuan-Zhu/Siyuan-Zhu/main/deploy/cloud-clock/move.sh) switch
```

It pauses `zeitgeist-clock-first` and starts the timer `zeitgeist-engine-night`. The way back is the same line with `back`.

`zeitgeist-clock-second` stays on. At 04:20 it starts GitHub's run. When the engine stopped before it paid for anything, that run makes the edition. When it stopped later, that run stops too: somebody has to look, and the last edition and the last page stay up. So look at 04:25 after the first nights. When the edition is out, the run pays nothing, and its green end starts the night's page.

## Music, page and link

The jobs `zeitgeist-music`, `zeitgeist-director`, `zeitgeist-page` and `zeitgeist-link` run the steps of `site_publish.yml` and `listening_link.yml` in this project. The setup makes them and nothing starts them yet. Each has its own account and its own keys, fetches main when it starts, and starts the next one when it ends, whatever became of it. The art director's job has no steps in the workflow file yet. Until it has, `zeitgeist-director` does nothing but start the page.

The repository variables of the night come from the bucket `git-readme-features-night-switches`, a file for each New York day. The edition's job writes it after its last step, and only that job may write there. Without that file a part stops before its first step.

`START_PARTS` in `scripts/cloud_night.py` is off. With it on, a night whose steps all ended well also starts the music, once: a second file, `<day>.started`, is written before the start and never twice. So a start that fails isn't tried again, and the edition's log says so in its last line.

GitHub's own page job starts after every night, at about 04:25. With `START_PARTS` on, it first asks whether these jobs are at work (`scripts/night_turn.py`). They write a sign of life into the private store every minute. While the last sign is younger than 15 minutes, or today's edition isn't out yet, GitHub's job does nothing. The same holds once the page is up, and after an upload that ended badly: then a person looks first. Otherwise it takes the night over, and Google's jobs then stop. When a job broke off in the middle of an upload, GitHub's job first puts the last page back.

Change `START_PARTS` by day only. A job that starts after the change reads the new line, so in the middle of a night both sides could be at work.

It starts four more times in the morning, from 04:50 to 07:50. While `START_PARTS` is off these starts make nothing. Each of them still starts one run of GitHub's link job, as every end of the page job does. With it on they look for a job that broke off after 04:25 and for a music start that failed. GitHub's own link job, which also runs every hour, needs no lock beside the link job here (tests/test_cloud_clashes.py).

To try one page by day, name it on main in `config/page_by_day.json` and start the job:

```
{"date": "2026-12-27", "action": "rollback", "night": "2026-12-27"}
gcloud run jobs execute zeitgeist-page --region us-east1 --project git-readme-features --wait
```

This sends the kept page of that night again and checks it; it is the same page unless something on it was taken down since. `rehearsal` without a night builds the newest page and uploads nothing; `tonight` with a night makes the page that is up again. The line counts on its `date` from 09:00 to 22:00 in New York, and it needs that day's file in the switches' bucket, which the edition from Google writes. Afterwards the job starts `zeitgeist-link`, as every night. Put `{}` back when it's done.

Don't cancel `zeitgeist-page` while it uploads: a container that is stopped can't put the last page back, as GitHub's job does.

## Undo

To give music, page and link back to GitHub: by day, with none of these jobs at work, set `START_PARTS = False` on main. The page job after GitHub's daily run then works as before, and its starts by the clock make nothing. The setup needn't run again.

To stop the nightly music, on GitHub and here: put `off` in `config/music_by_itself.txt` on main. A choice that has already started still ends. A page that is built or built again after that is quiet, also when its night has a song, unless that night's choice says `"music": true`. Taking away the variable `MUSIC_MONTH_USD` stops nothing, because the code's own limit then holds.

To stop the starts of the edition: pause all three timers. One that is paused already stays so. The Mac's start and GitHub's own timer stay as they are.

```
gcloud scheduler jobs pause zeitgeist-clock-first --location us-east1
gcloud scheduler jobs pause zeitgeist-clock-second --location us-east1
gcloud scheduler jobs pause zeitgeist-engine-night --location us-east1
```
