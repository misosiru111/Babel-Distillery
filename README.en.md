# Babel-Distillery

English | [日本語](README.md)

**Distill foreign-language texts with AI, and let what you read mature into your own dictionary and grammar book.**

![Home screen: a dark dot-matrix world map under a top navigation bar. Countries where you can talk with people light up; hovering a country shows each language's share of speakers and your level.](docs/images/en-home.png)

Paste a text you want to read. The AI translates it, breaks it down word by word, and explains its roots and grammar. Save it, and every word and pattern you met goes into a searchable word book and a grammar book. New words come back as typed-answer quizzes, and the world map slowly lights up as you learn.

1. **Distill**: the AI produces a translation, a word-by-word breakdown, roots and grammar notes.
2. **Mature**: check the result and save. Words, grammar examples, word forms and roots are stored locally.
3. **Check**: every 10 new words become a written quiz in both directions. Spelling variants are accepted automatically.
4. **Expand**: the more words you confirm, the brighter the countries where that language is spoken.

- **Interface**: English or Japanese.
- **Native language**: any of the 27 languages in the registry. Translations, meanings, explanations and quiz prompts are written in it.
- **Languages to learn**: any of the 27 languages in the registry. Latin and English also come with a grammar table of contents and a core vocabulary list.

## Getting started

Requires Python 3.11 or later.

```bash
git clone https://github.com/misosiru111/Babel-Distillery.git
cd Babel-Distillery
python -m venv .venv
source .venv/bin/activate            # Windows: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
streamlit run app.py
```

After the title screen, a short setup runs the first time you start the app.
The app only accepts connections from this computer (`server.address` in `.streamlit/config.toml`), because anyone who opens it can run analyses on your API key and change your settings. To use it from other devices, start it with `streamlit run app.py --server.address 0.0.0.0`, and only on a network you trust.

![Setup: "What do you want to learn?" with a row of language buttons; Latin and French are selected.](docs/images/en-setup.png)

1. **Display language**: English or Japanese, guessed from your browser.
2. **Native language**: the language translations and explanations are written in.
3. **Languages to learn**: pick as many as you like. ★ marks languages with a grammar table of contents and a core vocabulary list.
4. **Languages you read** (optional): shown as extra translations next to your native-language one.
5. **AI**: Claude, OpenAI, Gemini or Ollama, plus your API key. The key is stored only in `.env` on your computer.

Your choices are saved to `configs/profile.yaml` and can be changed later in Settings. Your learning data lives in `library/babel.db`, a single SQLite file. Neither file is tracked by git.

## Screens

Six screens, switched from the top navigation bar: Home, Read, Words, Grammar, Quiz and Settings. On-screen text is kept short; details sit behind the "?" next to each control. On the learning screens you can switch the language you're studying and toggle **Wide** (full window width) at the top right.

| Screen | What it does |
| :--- | :--- |
| Home | Dot-matrix world map that lights up with your progress; zoom, drag, full screen, per-country language breakdown, and **world reach**: the share of the world's population you can talk with. Right after a wheel zoom, page scrolling pauses briefly so momentum doesn't carry the page away |
| Read | Paste a text and analyze it. Check the interlinear view, fix the word, root, grammar and translation tables, then save. **Try a sample** fills in an example text. Speaker buttons read each sentence or the whole text aloud: with your browser's voice for free (Latin uses an Italian voice), or with an AI voice (Gemini, Ecclesiastical pronunciation for Latin) chosen in Settings |
| Words | Your word book: search, filter, sort, and open a word to see the forms you met, example sentences, quiz results, roots and your notes |
| Grammar | Your grammar book with a fixed table of contents. Inflection tables highlight the forms you've actually met; examples collect under each heading. The table of contents stays on screen and scrolls separately from the page |
| Quiz | Written quizzes in both directions, graded with spelling variants accepted. In sentence questions, the parts to translate are underlined and numbered from left to right, and the translation frame below has matching numbered blanks; you answer by number (blanks whose answer already appears in the sentence or the frame are dropped when the quiz is made). **Hints** adds grammar notes and word meanings. A broken quiz can be remade with the same words from the button next to the quiz picker (one AI call; that quiz's answer history is deleted). Also a collection of your mistakes and a practice drill |
| Settings | Languages, the AI provider and key, read-aloud voice and speed, your learning data, and importing an old Obsidian vault |

![Grammar screen: a table of contents on the left; on the right, the selected heading's description and inflection tables, with cells for forms you've met shown in reverse.](docs/images/en-grammar.png)

### Progress and the map

Each language's level is based on its core vocabulary list (basic words by frequency). It counts words you answered correctly in both quiz directions, plus words you marked as known. Stages double: 1/16, 1/8, 1/4 and 1/2 of the list, and then the whole list, give stages 1–5.

A country's brightness is the share of its people you can talk with: 1 − Π(1 − speaker share × level), normalized so that mastering all of its languages makes it white. Related languages give each other a small bridge bonus. Learning Latin, for example, slightly lights up Italy and Spain.

## Languages

| | Supported |
| :--- | :--- |
| Interface | English, Japanese (add a file to `locales/` for more) |
| Native language | All 27 registry languages |
| Languages to learn | All 27 registry languages |
| Grammar table of contents | Latin, English (headings in English and Japanese) |
| Core vocabulary list | Latin, English |

Languages without their own analysis config (`configs/languages/*.yaml`) use a generic one. Languages not written in the Latin alphabet (Russian, Arabic, Chinese …) get an extra "Reading" column.

### Adding more

- **A language to learn or a native language**: add it to `configs/language_registry.yaml`.
- **A dedicated analysis config**: copy `configs/languages/latin.yaml`. `{native}` in prompts is replaced with the learner's native language. The output schema is built from `table_columns`. `speech_lang` sets the browser voice language and `speech_style` the pronunciation for the AI voice.
- **A core vocabulary list**: put a tab-separated file (`rank`, `headword`, `lemmas`, `pos`) in `data/core_vocab/` and point `core_vocab` at it.
- **A grammar table of contents**: follow `data/grammar/latin.yaml`. Put English headings in `data/grammar/en/{language}.yaml`.
- **An interface language**: copy `locales/en.yaml`, translate it, and add it to `UI_LANGUAGES` in `core/i18n.py`.

## AI providers

| Provider | Base URL | API key |
| :--- | :--- | :--- |
| Claude | (default) | `ANTHROPIC_API_KEY` |
| OpenAI | `https://api.openai.com/v1` | `OPENAI_API_KEY` |
| Gemini | `https://generativelanguage.googleapis.com/v1beta/openai/` | `GEMINI_API_KEY` |
| Ollama | `http://localhost:11434/v1` | not needed |

- **Claude** uses the official `anthropic` SDK with structured outputs and streaming.
- **OpenAI-compatible endpoints** fall back from JSON schema to JSON mode to prompt-only output when needed.
- **Busy servers**: when the provider is overloaded (503 or 529), the app waits about 5 and then 12 seconds and retries. If it is still busy, it tries JSON mode once, then asks you to wait or pick another model.
- **Model list**: Settings and the setup ask your provider which models your key can use and offer those (embedding, speech, image and similar models are left out). You can still type any model name.
- **Test connection** checks your key and the model list, then sends a short message to the selected model. It warns you if the model is busy.
- **API keys**: a key saved in Settings (`.env`) takes precedence over an environment variable with the same name, such as a `GEMINI_API_KEY` left by another tool.
- **Calls**: one per analysis, one per quiz (made or remade), one light call for "Ask AI to recheck", a very short one for "Test connection", and one per sentence when you make AI voice audio (Gemini; saved and reused). The home screen makes no AI calls. Every call uses your provider's paid API.

## Your data

- **Storage**: everything is stored in `library/babel.db`. Change the location with `storage.db_path` in `configs/settings.yaml` or the `BABEL_DB_PATH` environment variable. To back it up, close the app and copy the file.
- **Safe saving**: each save is a single transaction; if anything fails, nothing is written. Saving the same text twice under the same source doesn't duplicate it.

## Data sources

| Data | Source | License |
| :--- | :--- | :--- |
| World map and borders | [Natural Earth](https://www.naturalearthdata.com/) 1:50m Admin 0 | Public domain |
| Population, language shares, country and language names | [Unicode CLDR](https://cldr.unicode.org/) | Unicode License v3 |
| Latin core vocabulary | [Dickinson College Commentaries Latin Core Vocabulary](https://dcc.dickinson.edu/latin-core-list1) | CC BY-SA |
| English core vocabulary | [New General Service List 1.2](https://www.newgeneralservicelist.com/) (Browne, Culligan, Phillips) | CC BY-SA 4.0 |
| Sample texts | *Carmina Burana* "Ecce gratum"; Jane Austen, *Pride and Prejudice* | Public domain |

## License

- The code is under the [MIT License](LICENSE).
- Data from external sources keeps its own license, listed in the table above.
- The core vocabulary in `data/core_vocab/` is CC BY-SA, with attribution at the top of each file.
- The license text for the files built from Unicode CLDR (`data/world/territories.json` and `names.en.json`) is in `data/world/LICENSE-UNICODE.txt`.

The project structure is described in the [Japanese README](README.md#プロジェクト構成).
