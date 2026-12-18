# AI Organiser

Paste messy notes (meeting notes, a voice-note transcript, a brain dump) and get a short summary plus action items with an owner and due date **only where the text actually gives them**. All tasks live in one place, ranked into a "Today" plan.

## Run it locally

```bash
git clone https://github.com/kotiya123/ai-organiser.git && cd ai-organiser
python -m venv venv && source venv/bin/activate      # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                  # optional: Windows PowerShell: Copy-Item .env.example .env
python app.py                                         # open http://localhost:5000
python -m pytest                                      # run the tests
```

**AI is optional.** With no key the app runs on a built-in rule-based extractor. To switch on the AI engine, put a key in `.env` (free Gemini key: https://aistudio.google.com/apikey), then restart the app. The banner at the top shows "AI extraction on" when the key is picked up. Any OpenAI-compatible API works (Gemini, Groq, OpenRouter, Ollama) via `LLM_BASE_URL` / `LLM_MODEL`. `.env` is git-ignored, no secrets are in the repo.

## What it does

- **Make sense of notes:** summary, project name, and tasks with owner / due date / priority. "Friday", "tomorrow", "next week", "12 Jan" are resolved to real dates relative to today.
- **Keep you organised:**
  - **Today:** your open tasks ranked by an explainable score. Each task shows *why* it ranked there ("overdue by 3d, marked high priority").
  - **Waiting on others:** tasks owned by someone else are separated from yours, so your list stays about *your* work.
  - **By project:** grouped, with open/done counts and the original sentence each task came from.
  - **Ask my notes:** question answering over past notes (AI mode; keyword search otherwise).
- **Hard cases (notes with no owner or date):** never invented. The task is kept and flagged "no owner – assign" / "no date – set" so you fix it in one click. "Someone should fix X" is **not** treated as an owner. Duplicate tasks across notes are skipped.

## Decisions and why

| Decision | Why |
|---|---|
| Flask + SQLite, vanilla JS | Runs anywhere with one `pip install`; nothing to configure; easy to read in review. |
| Dates resolved in Python (`dates.py`), not by the LLM | LLMs are unreliable at "what is next Friday". Plain code is testable. Even if the LLM returns "Friday", `_clean()` converts it. |
| LLM output is validated (`_clean`) | Models return code fences, `"null"` strings, invalid dates, made-up priorities. Nothing is trusted raw. |
| Rule-based fallback | App works with no key, and if the API fails/quota runs out the user still gets results plus a visible warning instead of an error. |
| Explainable priority score instead of asking the AI to "prioritise" | Predictable, testable, and the user can see why. Overdue > due today > due soon, plus a bump for high priority. |
| UI built with `textContent`, never `innerHTML` | Notes are user text; this avoids XSS. |

## How I used AI to build it

I used Claude (Anthropic) as a coding assistant to scaffold the Flask app, the extractor, the UI and the tests. I set the behaviour I wanted (never invent owners or dates, work without a key, explain the ranking), and then I tested it myself and did not take the output on trust:

- I ran every sample in rule-based mode first and fixed what looked wrong.
- I set up the Gemini key, then debugged the live API problems myself: a retired model name (HTTP 404), and a model that returned empty content. The app now shows the real error instead of a vague one.
- I compared the AI's output with each sample by eye, found tasks it missed, changed the prompt, and re-ran to confirm.

## Places the AI got it wrong

**1. The first rule-based extractor** (written by the AI) looked fine but my sample run showed three bugs:
- "Someone should look at the invoice bug" produced an owner called "Someone", exactly the "no clear owner" case the brief warns about. Fixed with a list of vague owners that map to no owner.
- Task text still contained "by Friday", because the regex that strips the date phrase expected no full stop at the end of the sentence.
- Lowercase voice transcripts ("ok so um … also i keep forgetting to email…") were one huge sentence, and "Oh and Thabo said he will…" lost its owner. Fixed by splitting on punctuation and on spoken fillers.

**2. The live AI missed tasks in the voice note.** My first run with Gemini returned only 3 of the 5 tasks: the stats assignment and Thabo's promise to share notes were missing. I added a prompt rule to include things other people promised and deadlines the speaker mentions. It then returned all 5, with Thabo under "waiting on others".

**3. The live AI silently dropped tasks that had no owner.** On the meeting-notes sample it returned only the tasks that named someone and left out "Someone should look at the invoice bug" and a "maybe" item. The brief treats missing owners as a hard case, so losing those tasks is worse than flagging them. I added a prompt rule to keep tasks with an empty owner or date, and re-ran the sample to check they now appear flagged "no owner".

**4. API problems.** The default model name I started with was retired for new users, and one model returned `null` content, which crashed the parser. The code now retries once without JSON mode, and falls back to the rule-based extractor while showing the real error.

Each fix that can be unit-tested has a test in `tests/test_app.py`.

## Testing

`samples/` has four note sets: structured meeting notes, a rambling voice-note transcript, a standup with no owners or dates, and a notes-with-no-tasks edge case. `python -m pytest` runs 23 tests over dates, extraction, API behaviour, validation and the fallback path. Tests never call a real API.

## What doesn't work yet / honest limits

- The **rule-based mode is basic**: it handles clear phrasing ("Sam will…", "I need to…", "action: …") but misses implied tasks and may keep filler words on messy transcripts. The AI mode is far better at this.
- Model names on Google's free tier change often. The AI mode was tested live with `gemini-3.5-flash-lite`; if the default is retired, set `LLM_MODEL` in `.env`. The unit tests mock the API and never call it.
- AI output varies slightly between runs, so I re-ran each sample more than once rather than trusting a single pass.
- Vague dates like "next week" are resolved to a guessed Friday, and "by Friday" said on a Friday means that same day.
- Single user, no login. Tasks assigned to anyone other than "Me" are treated as someone else's.
- Dates with no year assume the current year (or next, if clearly past). Times of day are ignored.
- When the AI is unavailable (for example Google returns HTTP 503 "high demand"), the app falls back to the rule-based extractor and shows the real error. Tasks created by the fallback can be worded differently from AI ones, so near-duplicates can appear. A simple retry with backoff is the next improvement.

## With more time

- Let the user set their own name so "Priya will…" can count as "mine".
- Editable tasks inline and drag-to-reorder; recurring tasks.
- Use AI to suggest a realistic daily plan from estimated effort, not just urgency.
- Evaluate the AI extractor on a labelled set of notes (precision/recall) and store the results in the repo.
- Deploy a live demo (Render / Fly) and add a 3-minute walkthrough video.

