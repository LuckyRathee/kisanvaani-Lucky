# AI log

I'm using an AI coding assistant (Claude, in Claude Code) to help with this project. This log lists the main things I asked it to do, where it got things wrong, and what I changed. I check everything it produces before it goes in the repo.

| Date | What I asked AI to do | Where it went wrong / what I changed |
|---|---|---|
| Fri 4 Dec | Go through the data pack: profile all 17 CSVs, the feeds and the eval questions, and read the 12 documents | Its first check said `depot_inventory.csv` had duplicate `depot_id`s. That's wrong: the key is depot + item together, so the same depot appearing 15 times is expected. |
| Fri 4 Dec | Look into the Erode groundnut price | At first it only said "the feed is stale". It missed that the price table's 1 Dec row is a copy of that stale feed record, which would have broken the stale-price question if I'd trusted the table. I caught this when going back over the output. |
| Fri 4 Dec | Work out where the eval's expected numbers come from | It explained Q047's "1720" as a rounded first-week average and sounded sure about it. It's also simply the 5 Nov price, so I've written it down as an open question instead. |
| Fri 4 Dec | Check why the Hindi and Marathi PDFs read badly | It first said they needed OCR based on one tool's output. I had it test a second PDF library before believing it. Both gave the same garbled text, so the conclusion held, but the first claim wasn't backed up. |
| Fri 4 Dec | Help me plan the architecture and pick models | Used as a starting point. I chose Python/FastAPI because I can change it myself without help, and Sarvam because of its Indian-language support. Its first plan assumed Sarvam embeddings, but Sarvam's model list showed the embedding model needs special access, so I switched to running bge-m3 locally. |
| Sat 5 Dec | Draft the README design note, DATA_QUALITY.md and this log from the analysis | I asked for plain wording, the way I'd explain it myself. It also wrote two lines in this log saying I'd done checks it had actually done, so I corrected them. Still to do: read the whole design note line by line before the final submission. |
