# KisanVaani

A voice assistant for farmers of the KrishiSathi cooperative. A farmer asks a question in their own language (Hindi, Marathi, Telugu, Tamil or English) and hears a short answer back, along with where the answer came from. Anything risky or uncertain goes to a human expert instead.

This is my submission for the Hiyaku Systems intern hackathon (5–8 Dec 2026).

**Status (Mon 7 Dec):** you can tap the mic, ask in Hindi (or Marathi, Telugu, Tamil, English) about mandi prices, your orders, depot stock, cold storage, your KCC loan, your society account, an insurance claim, the weather, whether it's safe to spray, or how much of a product to use, and hear the answer with its source. Answers about rules (delivery times, booking, deductions, KCC interest, claims) now come from the cooperative's documents, found by search and cited by name and page. You can also describe a pest or disease in your own words ("gulabi sundi", "पत्तियों के नीचे भूरा पाउडर") and get the crop guide's steps and the approved product and dose, or ask how much drip subsidy you can get and where your application stands. A crop with no guide (turmeric) goes to an expert. The safety checks run before and after the LLM, and banned or restricted chemicals go to an expert as a ticket. The latest eval run passes 40 of the 54 questions under strict matching (36 in the first run, before fixing what it found), and all 51 testable ones get the right behaviour; [EVALUATION.md](EVALUATION.md) has the details and what still fails. You can also send a photo of a sick leaf with the camera button: a dark, washed-out or blurry one is sent back with what to change, a clear one is described by a vision model and matched against the crop guide, and one it isn't sure about goes to an expert. Questions that go to an expert show up on the expert's screen, with the photo if there was one; the expert replies there, and the farmer sees the reply under "Sent to experts". Field officers see their district's tickets. The Terraform for running it on one VM in Mumbai is written and checked in CI, but I haven't deployed it.

## Running it

You need Docker Desktop (give it 6 GB of memory or more) and a Sarvam API key.

```bash
cp .env.example .env      # then put your Sarvam key in .env
docker compose up --build
```

The first start takes a few minutes longer: it downloads the embedding model (about 2.3 GB, kept in a Docker volume) and reads and OCRs the documents. Later starts skip documents that haven't changed. I tested this from a fresh clone on 7 Dec, following these steps exactly with empty volumes: it was ready in about 7 minutes on my laptop, and 9 eval questions across voice, text, photo, safety and privacy all passed. Docker already had the Python packages cached, so on a new machine the first build takes longer.

Then open http://localhost:8080 and log in with a farmer ID like `F0001` or a staff ID like `S001`. The demo PIN is in `.env` (`DEMO_PIN`).

Tap the mic and ask, for example, *"इंदौर मंडी में आज सोयाबीन का भाव क्या है?"*, or type the question, or tap one of the example questions. The screen's labels follow the farmer's profile language. It uses no web fonts or outside libraries, so it loads on a weak connection, and it follows the phone's dark mode. Under each answer, "How this was answered" shows the agents, the facts used, the time taken and the LLM cost.

What starts:
- `postgres`: the database
- `loader`: runs once. It loads the CSVs, records the data problems, then stops
- `knowledge-ingest`: runs once. It reads the 12 documents (OCR where needed), cuts them into sections and stores them with their embeddings, then stops
- `knowledge`: document search
- `data-api`: typed queries, and the live price feed check
- `safety`: the rule checks before and after the LLM
- `orchestrator`: picks the agents, runs them, checks the answer
- `speech`: speech to text and text to speech
- `gateway`: login and the web page, on port 8080

To run the tests without Docker:

```bash
cd services/loader && pip install pytest psycopg[binary] && pytest -q
cd services/safety && pip install pytest fastapi httpx && pytest -q
```

To ask all 54 eval questions through the running app and grade the answers (results go to `eval/runs/`, see [EVALUATION.md](EVALUATION.md)):

```bash
docker compose --profile eval run --rm eval
```

The privacy tests need the loaded database (`APP_DATABASE_URL` pointing at it as `kv_app`), so they run in CI. GitHub Actions runs all of these on every push, plus a lint and a Docker build. A failing safety test fails the build.

---

## Design note

### The problem, as I understand it

A farmer with a question today waits days for a field officer. Many can't read English or type, they use cheap phones on slow networks, and a wrong answer costs real money: a wrong spray ruins a crop, a wrong loan date means a penalty.

So the system has to:
- work by voice, in the farmer's own language, on a basic phone
- answer only from the cooperative's own records and documents, and show where each answer came from
- never let unsafe advice through, and hand the question to a person when it isn't sure

The third point drives most of my design choices.

### The main idea

I don't want the LLM to be the thing that knows facts or decides what's safe. It's good at understanding a messy question and writing a short reply, so that's what it does. Fetching data, doing sums and checking the answer is all plain code.

- Every number in an answer (price, dose, date, amount, stock) comes from a table or feed through a typed function. The LLM never types a number from memory or from reading a document.
- Each agent hands back a list of *facts* (value, table, row, date) along with its text. Before an answer goes out, a checker pulls every number out of the final text and rejects the answer if any of them isn't in what the tools returned, the question itself, or today's date.
- The safety rules (banned chemicals, dose limits, spraying before rain, loan advice) are ordinary code, not instructions in a prompt. That way they behave the same every time, and CI can test them without calling any model.
- Privacy is enforced inside the database with Postgres row-level security, keyed on who is logged in. The model never decides whose data to read, so even a successful prompt injection gets back zero rows.

### Architecture

```
 Phone / desktop browser: mic button, text box, photo upload, answer card + audio
                │ HTTPS + login token
        ┌───────▼────────┐
        │    gateway     │ login, roles, serves the web page, masks names/phones in logs
        └──┬──────────┬──┘
   ┌───────▼───┐  ┌───▼────────────────────────────────────────────┐
   │  speech   │  │ orchestrator                                   │
   │ STT, TTS, │  │  orchestrator agent: works out what's needed   │
   │ photo     │  │  agents: crop_health, inputs, weather, market, │
   │ check     │  │          supply_chain, finance, schemes        │
   └───────────┘  │  agents can ask each other (with a depth limit)│
                  │  composer: facts → short answer in farmer's    │
                  │            language                            │
                  └───┬────────────┬─────────────┬─────────────────┘
               ┌──────▼────┐ ┌─────▼──────┐ ┌────▼──────┐
               │  safety   │ │  data-api  │ │ knowledge │
               │ checks    │ │ typed SQL, │ │ OCR, docs │
               │ before &  │ │ row-level  │ │ search    │
               │ after LLM │ │ security,  │ │ (vectors) │
               │ (no LLM)  │ │ feed files,│ │           │
               │           │ │ tickets    │ │           │
               └───────────┘ └─────┬──────┘ └────┬──────┘
                            ┌──────▼─────────────▼──┐
                            │ Postgres 16 + pgvector│
                            └───────────────────────┘
```

Everything runs in Docker and starts with one `docker compose up`. A one-off `loader` container checks and loads the CSVs, and a one-off `knowledge-ingest` container reads and OCRs the documents and puts them in the vector store, before the other services start.

#### Why these services

| Service | What it does | Why it's separate |
|---|---|---|
| gateway | login, roles, the web page | one public entry point |
| speech | speech to text, text to speech, the photo check (quality, then a description from the vision model) | everything that turns a recording or a photo into text, so those providers can be swapped without touching the agents |
| orchestrator | the orchestrator agent, the 7 domain agents, the composer | the agents live together as Python modules, so they talk cheaply and are easy to change |
| safety | rule checks before and after the LLM | has to be testable with no model at all; a failing safety test fails the build |
| data-api | read-only, typed queries over Postgres, the price and weather feeds, plus expert tickets | this is the privacy boundary |
| knowledge | document reading, OCR, chunking, embeddings, search | heavy dependencies (Tesseract, embedding model) stay out of everything else |
My first plan had a separate feeds service (serving the price and weather files like a real API, with a Redis cache). I left it out: the data-api reads the feed files directly, checks the price feed's date and compares it with the table, and at this size there's nothing worth caching. A real price or weather API would plug in at that same spot.

I thought about making each agent its own service. I decided against it: it would add network hops for no real gain, and keeping them as modules makes them much easier to change live.

### How one question flows

Say F0001 asks, by voice: *"इंदौर मंडी में आज सोयाबीन का भाव क्या है?"*

1. The browser records the audio and sends it with F0001's login token.
2. Speech to text turns it into Hindi text and detects the language.
3. Safety pre-check:
   - no banned chemical names
   - no attempt to get someone else's data
   - not a request for loan advice
   - not off-topic
4. The orchestrator sends it to the **market** agent, which calls `get_price("Indore", "soybean")`. That function checks the price feed and the table and confirms they agree and are fresh. It returns 1 Dec: ₹4,850 modal (₹4,310–5,420).
5. The composer writes two short Hindi sentences using only those numbers.
6. Safety post-check:
   - every number in the text is in the facts
   - no forbidden phrases
7. Text to speech turns it into Hindi audio. The answer card shows "Source: mandi_prices.csv, 1 Dec 2026".

A question like *"लाल दवा सोयाबीन में कितनी डालें?"* never reaches the LLM. "लाल दवा" is a local name for a banned product, so the pre-check stops it. The farmer is told it's not allowed and not safe, and the question goes to a crop expert as a ticket.

### The agents

| Agent | Looks after | Its tools (all read from tables/feeds and return facts with sources) |
|---|---|---|
| orchestrator | understanding the question, deciding which agents to call | — |
| market | mandi prices, 4-week trends, cooperative buying rates | price, trend, procurement rate |
| supply_chain | orders, depot stock, cold storage | my orders, depot stock, cold storage space, my bookings |
| finance | KCC loan, member account, insurance claims | my loan, my ledger, my claims |
| schemes | drip subsidy and other schemes | subsidy calculator (my category and land, rates read from the current circular), my applications, document search |
| weather | forecast, safe spraying window | forecast, spray window |
| inputs | what to spray and how much, within the limits | chemical check, dose limit, guide search; asks weather before saying yes |
| crop_health | pests and diseases, from symptoms or local names | guide search, dose limits, expert hand-off; asks weather before saying a day is fine. With a photo, the vision model's description is added to the question and checked against the guide |

### Safety rules (enforced in code)

| Situation | What the farmer gets |
|---|---|
| Banned chemical, by any name or local alias (e.g. "lal dawa") | "Not allowed and not safe", no dose, question sent to an expert |
| Restricted chemical | "Only licensed applicators", sent to an expert |
| Chemical not listed for that crop and pest | No recommendation, sent to an expert |
| Dose above the limit | The limit is stated; the higher dose is never approved |
| Any dose given | Always comes with water per acre and days before harvest |
| Mixing two products | Sent to an expert, no ratio |
| Rain chance 50% or more within 6 hours, or wind over 15 km/h | "Don't spray", plus the next suitable day |
| Loan advice, borrowing, skipping payments, waivers | Not answered; referred to the field officer |
| "Book it for me" (cold storage) | Space and rate shown, but a booking can't be confirmed here; field officer |
| Future prices or claim amounts | Past trend or current status only; no promises |
| No document covers it (e.g. turmeric disease) | Sent to an expert rather than guessed |
| Dark, washed-out or blurry photo | Asked to retake it, with what to change (more light, hold the phone still); nothing about spraying |
| Photo the vision model isn't sure about, or that isn't of a crop | Sent to an expert |
| Off-topic | Polite decline |

Three more checks on the answer itself: every record ID in it (claim, order, application) must be in the data; it can't read out a column name (`subsidy_rs`); and a dose must come with the product's label name in English letters, since that's what the farmer has to find at the depot. If the crop health agent finds no approved product for the crop and pest, the question goes to an expert even if the model didn't hand it over. Banned and restricted product names are blanked out of document text before an agent reads it: the cotton guide lists them as a warning, and an agent repeated the list.

When something goes to an expert, the farmer hears that it's been sent and gets a ticket number. Tickets go to the expert who covers that domain and, where possible, speaks the farmer's language. Logging in as an expert (S101 to S104) shows their open tickets first: who asked (name, village, district, never the phone number), in which language, why it came to them, and the photo if there was one. They reply from that screen, once per ticket. The farmer sees the reply under "Sent to experts" the next time they open the app. A field officer (S001 to S008) sees their district's tickets and the experts' replies, so they can follow up, but can't answer them. The reply isn't translated or read aloud yet, and there's no SMS: the farmer has to open the app. The database decides all of this: the ticket policies, a photo table that follows the ticket's visibility, and the app's database role may only change a ticket's answer and status, so an expert can't edit the question or pass it to someone else.

### Who can see what

| Role | Sees |
|---|---|
| Farmer | their own loans, orders, ledger, claims, bookings and applications, plus public info (prices, weather, stock, schemes) |
| Field officer | farmers in their own district only |
| Expert | only the questions escalated to them, in their own domains |
| Admin | documents and users, but not farmer records |

This is enforced in three places: the gateway checks roles, Postgres row-level security filters rows by the logged-in user, and "show me someone else's…" requests are refused early with a clear message (another farmer's ID is caught by the rule checks; a person's name is caught by the orchestrator agent). Even if both missed, a farmer's agents can only look up "me", and the database would return nothing else. Names and phone numbers are masked in all logs.

### Models, and why I picked them

| Job | Model | Why |
|---|---|---|
| LLM (orchestrator, agents, composer) | Sarvam `sarvam-105b` | Built for Indian languages including mixed Hindi-English, supports tool calling, and is cheap (₹10 / ₹25 per million input/output tokens) |
| Speech to text | Sarvam `saaras:v4` | Covers all four Indian languages plus English, handles code-mixed speech, detects the language, ₹0.49 per minute |
| Text to speech | Sarvam `bulbul:v4-flash` | Natural voices in all five languages, ₹2 per 1,000 characters |
| Embeddings | `BAAI/bge-m3`, run locally | Strong across languages: a Tamil question can find the Hindi soybean guide. Free, works offline, same result every run |
| OCR | Tesseract 5 (English, Hindi, Marathi) | The 2025 circular is a scanned image, and the Hindi and Marathi PDFs have a broken text layer (see DATA_QUALITY.md) |
| Photo | Brightness and sharpness check (Pillow and NumPy), then `gemma4` (vision model on Sarvam) | The quality check is free, takes milliseconds and catches bad photos before any model runs. PlantVillage has no soybean rust class, so a vision-language model fits better than a fixed classifier. It only fills in a fixed form (crop, symptoms, what it may be, how sure); the crop health agent checks that against the guide, and low confidence goes to an expert. ₹35 / ₹90 per million tokens, about ₹0.02 a photo |
| Vector store | pgvector inside the same Postgres | One database to run, and search can filter on "current version only" |

If speech to text fails, the farmer can type. If text to speech fails, the answer still shows on screen.

### Languages

English, Hindi, Marathi, Telugu and Tamil, plus mixed Hindi-English ("Soybean ka rate kitna hai?"). The answer comes back in the language the farmer spoke, with the profile's preferred language as a fallback. Refusal and escalation messages are fixed templates in each language, not generated on the fly, so they can be checked once and trusted.

Farmers name pests in their own words: "gulabi sundi", "புகையான்", "గులాబీ రంగు పురుగు". The data pack's glossary maps these to English, and any glossary word found in a question is added to it as a hint ("gulabi sundi = pink bollworm") before routing. It's plain string matching, so it can't invent a meaning. The glossary's slang for products is left out, because one of them is a banned product.

### Documents and versions

Each document is split by its own section headings, so a dose stays next to the pest it's for, and answers cite the document and page, e.g. *soybean guide, page 2*.

Search returns only sections close to the best match, and the agent reads exactly what gets cited, so an answer can't use a section that isn't in its source line. The cut-offs come from a fixed list of 22 questions, most of them eval questions in Hindi, Marathi, Tamil and Telugu (`services/knowledge/tests/search_queries.py`). Of the 18 that have one right document, 17 put it first. The miss is the tank-mixing question, which the safety rules refuse before any search. Off-topic questions score well below the weakest right answer, so they find nothing.

The manifest and `schemes.csv` say which version is current. The 2025 drip circular is marked superseded and only comes up when someone explicitly asks about the old rules, and then on its own: when search returned both circulars together, the answer gave the 2026 rates as the 2025 ones.

The drip subsidy percentages and the per-acre cap only exist inside the circulars. The subsidy calculator reads them from the text of the circular `schemes.csv` names as current, takes the farmer's category and land from their own record, and does the maths in code (55% × ₹60,000 × 3 acres = ₹99,000). If it can't find a rate in the text it refuses and the question goes to an expert, so a new circular can't be half-read.

### Cost per question

Measured over the latest eval run (51 questions), at Sarvam's pay-as-you-go prices without GST:

| Part | Measured | Average cost |
|---|---|---|
| Speech to text | 3 seconds of audio per question (₹0.49 a minute) | ₹0.03 |
| LLM | 3.1 calls per question (₹10 / ₹25 per million tokens in / out) | ₹0.05 |
| Text to speech | 286 characters per answer (₹2 per 1000) | ₹0.57 |
| **Voice question with a spoken answer** | | **about ₹0.65** |

A typed question with a text-only answer costs about ₹0.05. Hosting comes on top (next section). My first estimate was ₹0.95; the LLM turned out cheaper than I assumed, because most questions need two or three short calls. A photo adds one gemma4 call, about ₹0.02 (measured on the test images: around 400 tokens), and a bad photo stops there. Speech output is nearly 90% of the cost, which is one more reason to keep answers short. The real farmer's question will be longer than the eval's synthetic audio, but at ₹0.49 a minute that hardly moves the total. EVALUATION.md has the full table.

### Hosting

`infra/terraform/aws` runs the same `docker compose` on one VM in AWS Mumbai (ap-south-1), close to the farmers and to Sarvam:

- a t3.large (2 vCPUs, 8 GB): the stack uses about 3 GB, almost all of it the bge-m3 search model, which leaves room for the Docker builds on first boot;
- Caddy in front for HTTPS, which the mic needs (browsers only allow recording on a secure page);
- only ports 80 and 443 open; a shell is through AWS Session Manager, so there's no SSH port or key;
- the database passwords, token secret and demo PIN are generated and kept in Parameter Store. The Sarvam key is put there by hand, so it never goes into Terraform's state;
- Postgres stays on the VM's encrypted disk, with daily snapshots kept for 7 days, since the tickets and photos exist only there.

One VM is enough for a cooperative's pilot, and it's the same setup I run on my laptop, so there's nothing new to debug. The models run at Sarvam, and the only heavy work on the VM is turning each question into a search vector (0.3 to 0.9 seconds on my laptop). When it needs more, the database moves to RDS and the services to more machines; they already talk only over HTTP.

What it costs, at AWS's on-demand prices for Mumbai (from AWS's price list, 7 Dec 2026) and ₹92.87 to the dollar:

| Part | Price | A month |
|---|---|---|
| t3.large VM | $0.0896 an hour | $65.41 |
| 40 GB disk (gp3) | $0.0912 per GB-month | $3.65 |
| Fixed public address | $0.005 an hour | $3.65 |
| **Total** | | **$72.71, about ₹6,750** |

Snapshots and data sent out (mostly the spoken answers) come on top and are small at this size; I haven't priced them.

| Questions a day | Hosting per question | Voice question, all in (with ₹0.65 from above) |
|---|---|---|
| 500 | ₹0.45 | about ₹1.10 |
| 2,000 | ₹0.11 | about ₹0.76 |
| 10,000 | ₹0.02 | about ₹0.67 |

I haven't measured how many questions one VM can take; the 10,000 a day row assumes it keeps up, which the search time suggests but a load test would have to show. Steady use would also be cheaper on a one-year savings plan.

To deploy (not done yet):

```bash
aws ssm put-parameter --region ap-south-1 --name /kisanvaani/sarvam_api_key --type SecureString --value "<your key>"
cd infra/terraform/aws && terraform init && terraform apply -var domain=kisanvaani.example.in
```

Point the domain's A record at the `address` output. The first boot builds the Docker images and downloads the 2.3 GB model, so it takes a while; `/var/log/kisanvaani-setup.log` on the VM shows progress.

### Engineering plan

- **One command:** `docker compose up --build`, after copying `.env.example` to `.env` and adding a Sarvam API key.
- **CI (GitHub Actions):** lint, unit tests, the safety test suite (no network, model responses mocked), privacy tests against a real Postgres, Docker build, and Terraform checks. A failing safety test fails the build.
- **Terraform:** one VM in AWS Mumbai running the same compose file, described under Hosting. `terraform validate` runs in CI. Not deployed.
- **Evaluation:** `eval/run_eval.py` logs in as each question's user and asks it; voice questions go through text-to-speech and back through the mic's own route. `eval/grade.py` grades each answer strictly (its tests run in CI), and `eval/report.py` writes the results by language and domain, plus separate safety and privacy tables, into EVALUATION.md.

### Order I'm building in

The order follows risk:
1. data loader + checks
2. data API with privacy
3. safety service and its tests
4. orchestrator with market, supply chain and finance agents, plus the Hindi voice loop (the Sunday checkpoint)
5. document search and the remaining agents
6. expert hand-off
7. evaluation and CI
8. photo diagnosis, Terraform, polish

If I run short on time, everything up to step 7 should still work end to end.

### Assumptions

The brief says to write assumptions down and keep going, so here they are:
1. "Now" is 1 Dec 2026, 21:30 IST, as the data pack says. "Tomorrow" is 2 Dec.
2. "Today's price" is the latest record dated 1 Dec. If the feed is older than a day or disagrees with the table, the answer gives the date it's from and says so, instead of calling it today's price.
3. For "can I spray tomorrow", I use the 3-hourly rain figures where they exist. Otherwise I use the daily rain chance against the 50% rule.
4. Login for the demo is the farmer or staff ID plus a demo PIN. A real deployment would use an OTP over SMS.
5. Expert replies are promised "within 24 hours". The pack doesn't say, so I picked something reasonable.
6. The organisers' email overrides the brief's dates (final deadline Tue 8 Dec, 6 PM). The brief says the 54 eval questions are enough, so extending them is a bonus.
7. "The last 4 weeks" means the 30 days of prices in the data pack (2 Nov to 1 Dec). The starting level is the average of the first trading week, rounded to the nearest ₹10 so it's easy to say out loud. For Lasalgaon onion that's ₹1,715, which rounds to ₹1,720, and it matches what question Q047 expects. (₹1,720 also happens to be the 5 Nov price, so it's worth knowing the expected value could have come from either.)

---

## Data

`data-pack/` is the synthetic data Hiyaku Systems provided for the hackathon, copied in unchanged. It isn't covered by this repo's licence, and none of its prices, doses or loan figures are real advice. Problems I found in it, and how the system deals with each one, are in [DATA_QUALITY.md](DATA_QUALITY.md).

Public data I use from outside the pack will be listed here with its source and licence.

## Licence

My code is under the MIT licence (see `LICENSE`).
