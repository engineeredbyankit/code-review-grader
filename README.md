# Code review grader

A small command line tool in Python. It checks which known issues in a pull request a reviewer found, and which ones they missed. The reviewer can be a person or an AI tool.

## Why I built it

I do freelance work where I check and compare code written by AI models. There are a lot of AI tools that review code now too, and I wanted to know how much they really find. You can't tell that from the number of comments, because a review can have ten of them and still miss the real bug. So I built this tool, where I first write down what's wrong in a pull request and then check if the reviewer found it.

## What it does

You write down the issues that you know are in a pull request, and a reviewer comments on it. For each of these issues, the grader says if the reviewer caught it, came close or missed it.

An AI model, the judge, answers only one question: does this comment describe this issue? It's asked 3 times, and if the answers aren't all yes or all no, a person decides. Everything else is plain code, so the same answers always give the same score.

One review can be luck, so the reviewer looks at the same change 3 times. This is from the [report of the example](example/report/R1-report.md), with one known issue:

> **Caught 1 of 1 known issues** (95% range 21% to 100%)
>
> | Issue | Severity | Run 1 | Run 2 | Run 3 | Overall | Caught in |
> | --- | --- | --- | --- | --- | --- | --- |
> | C01-1 | high | caught by c1 (didn't say why) | close, c1 (vague) | caught by c1 (not on the listed lines) | caught | 2 of 3 runs |
>
> - C01-1: TAX\_RATE is typed as 0.02, which is 2%. The tax is 20%, so it should be 0.20.

`c1` is the first comment of a run. The range is so wide because one issue says very little about a reviewer.

## Try the example

You only need Python 3.11 or newer (`python3 --version` shows yours). The example is made up, and the judge's answers come from a file, so it works without a key. Run this in the project folder:

```bash
mkdir -p ~/grader-example/{answers,labels,reports}

python3 -m grader grade --keys example/keys --reviews example/reviews \
  --answers ~/grader-example/answers --fake example/fake/answers.json --yes

python3 -m grader report --keys example/keys --reviews example/reviews \
  --answers ~/grader-example/answers --labels ~/grader-example/labels \
  --reports ~/grader-example/reports --reviewer R1
```

The report is now in `~/grader-example/reports/R1-report.md`.

## Use a real judge

`grade` first shows how many calls it needs and waits for your yes. It asks 3 times about each comment and issue, so that's 15 for the example. If it stops halfway, run it again, and it only asks what's missing.

Each judge needs its own folder for the answers. For the report, use that folder as `--answers`.

### With the claude command

You need [Claude Code](https://code.claude.com/docs/en/overview), signed in with your own plan.

```bash
mkdir -p ~/grader-example/claude

python3 -m grader grade --keys example/keys --reviews example/reviews \
  --answers ~/grader-example/claude
```

It asks `claude-sonnet-5-6`, or the model that you name with `--model`. Your plan is only for your own runs. For something that other people use, Anthropic [asks for an API key](https://code.claude.com/docs/en/legal-and-compliance).

### With an API key

First, run this command exactly as it is:

```bash
read -rs GRADER_API_KEY && export GRADER_API_KEY
```

The terminal now waits on an empty line. **Your key goes there, not into the command.** Paste it and press Enter. You won't see it.

Then give `grade` the full name of a model and the address of its provider. It has to be an address for OpenAI-style calls, without the `/chat/completions` at the end. This is for Google:

```bash
mkdir -p ~/grader-example/google

python3 -m grader grade --keys example/keys --reviews example/reviews \
  --answers ~/grader-example/google --model gemini-3.5-flash-lite \
  --address https://generativelanguage.googleapis.com/v1beta/openai
```

The key only goes to that address, and it's never shown or saved. Without one, `grade` stops with "Add your API key to proceed".

You can also copy `.env.example` to `.env` and put your key in there. Git ignores that file, and this line loads it:

```bash
set -a; source .env; set +a
```

## How it decides

A comment catches an issue when it says that something is wrong, it's about the same code, and it's the same problem. It doesn't have to say why, and it can be on another line or in the summary. The report just adds a note.

For one issue in one run, the first line that fits is the result:

| Result | When |
| --- | --- |
| caught | The judge said yes to a comment all 3 times. |
| needs a person | The judge's 3 answers about a comment aren't all yes or all no. |
| close | A comment comes near it, but blames the wrong cause, says the problem is fine, doesn't make clear which code it means, or only asks to check it. |
| missed | None of these. |

Use `label` to settle what needs a person. With `--answers` and the judge's folder, it only shows what the judge left open. Your answer always beats the judge's.

Overall, an issue is caught when more than half of the finished runs caught it. With fewer than 3 finished runs, it stays open. As long as one issue is open, the report is a draft.

Comments about anything else are called unlisted, and not wrong, because they can be real problems that you didn't know about. They don't change the score.

## Use it for your own reviews

You write one answer key for each change, and `fetch` writes one review file for each run. Both are JSON, and only `name` can be left out.

**The answer key** ([example](example/keys/C01.json))

| Field | What goes in it |
| --- | --- |
| `spec_version` | "1.0" |
| `change_id` | a neutral ID, like "C01" |
| `repo`, `base_commit`, `head_commit` | which code it's about, with full commit IDs. The review has to be on `head_commit`. |
| `issues` | the known issues, each with the fields below |
| `id` | a neutral ID, like "C01-1" |
| `problem` | what the code does wrong, and why |
| `result` | what goes wrong because of it |
| `places` | every place where a right comment could be: `file`, `version` ("after", or "before" for deleted lines), `start_line`, `end_line` and `name`, the function or class |
| `counts`, `does_not_count` | examples of comments that should count, and of similar ones that shouldn't, at least one each |
| `severity` | "high", "medium" or "low" |
| `notes` | anything for yourself, or empty. The judge doesn't get it. |

**The review** ([example](example/reviews/C01-R1-run1.json))

| Field | What goes in it |
| --- | --- |
| `spec_version`, `change_id` | the same as in the answer key |
| `reviewer` | a code name, like "R1" |
| `run` | 1, 2, 3 and so on |
| `finished` | `true`, or `false` if the review crashed or never came |
| `comments` | the comments, each with the fields below, or an empty list |
| `id` | any ID, like "c1" |
| `kind` | "line", "file" for a whole file, or "general" for a summary |
| `file`, `version`, `start_line`, `end_line` | where the comment is, and `null` for what doesn't fit the kind |
| `text` | the text of the comment |

**The commands**, in the order you need them

| Command | What it does |
| --- | --- |
| `check` | lists what's wrong with your answer keys and reviews |
| `fetch` | gets one review from a pull request on GitHub and writes the review file |
| `label` | asks you the same questions as the judge, and lets you sort the unlisted comments |
| `grade` | asks the judge |
| `compare` | shows how often the judge matched you, and where it didn't |
| `report` | writes the report for one reviewer, as Markdown and as JSON |

`--help` after a command shows its options. `fetch` has the most:

```bash
mkdir -p ~/my-files/{keys,reviews,raw,labels,answers,reports}

python3 -m grader fetch --keys ~/my-files/keys --reviews ~/my-files/reviews \
  --raw ~/my-files/raw --change C01 --link https://github.com/example/shop/pull/12 \
  --account 'table[bot]' --reviewer R1 --run 1 --finished yes --names "table reviewer"
```

**What to watch out for**

- Keep your files out of this project, so they don't end up in git. Keep the answer key out of the reviewed project too, because an AI tool could read it there.
- Finish the answer key before you read a review, and label before you see the judge's answers. Otherwise, one sways the other.
- Every run needs its own pull request, each from a new branch with the same commit. Otherwise, the reviewer can read what was written the last time.
- Wait until the reviewer is done before you start `fetch`. It only gets what's there at that moment. To get a review again, delete its file in both folders first.
- `fetch` replaces the account name and every name after `--names` with the code name. Type names in small letters, or it only finds that exact spelling. Its last line shows if a name is still in the texts.
- The `--raw` folder has the real names in it, so don't show it to anyone who labels.
- The judge's provider gets your issues and the comments. Keep that in mind with private code.

## What it can't do

- It doesn't rank reviewers. With only a few issues, luck can decide who comes first.
- It never sees the code. A mistake in your answer key is a mistake in the score.
- The judge can be wrong. The report says that it isn't checked enough until you've labelled 30 results, at least 10 of them caught and 10 not.
- `fetch` only gets comments. Findings under "Checks" are missing, and so are the extra titles and suggested changes that GitHub shows next to some comments.

Nobody has tried these yet:

- an API key from a provider other than Google
- a real error or a blocked question from a provider. The tests only have made-up ones.
- `fetch` with a private project, which needs a token in `GRADER_GITHUB_TOKEN`
- Windows. On Linux, only the tests and the example were run.
- the judge with real reviews. On the 19 made-up comments in the tests, `claude-sonnet-5-6` was always right.

## Using the code

The tests need `pytest`. Run this in the project folder:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install pytest
python -m pytest
```

The 19 tests with the real judge only run when you ask for them, because they use your own plan. They need the `claude` command and make 57 calls:

```bash
python -m pytest -m real
```

You can read the code and try it out. It has no license, so please ask me [on LinkedIn](https://www.linkedin.com/in/engineeredbyankit) before you use it for your own work.
