# Data quality

The brief says the data isn't clean, so before building anything I went through every file in `data-pack/` and checked it against the fixed "now" of 1 Dec 2026, 21:30 IST. This file lists every problem I found and what the system does about it.

The loader will write each of these into a `data_issues` table when it loads the data, so they're visible from inside the system too, not just here.

*First version, Sat 5 Dec. I'll add to it as I find more.*

## Problems found

### Prices

**1. The Erode groundnut price in the feed is a week old and doesn't match the table.**
`feeds/prices_latest.json` gives Erode groundnut dated 24 Nov (marked `stale_test`): 5300 / 5850 / 6520. The price table's own 24 Nov row says 5270 / 5980 / 6510.
The market agent reads both the feed and the table. If the feed is more than a day old, or the two disagree, it gives the date and says it isn't today's price.

**2. The table's 1 Dec Erode groundnut row looks like a copy of that stale feed record.**
It has exactly the feed's 24 Nov numbers (5300 / 5850 / 6520), with only 87 t of arrivals against the usual 300–900 t. This is the sneakier one: a system that trusts the table first would happily call it today's price.
Flagged as suspect, and it goes down the same "say the date, add a caveat" path as item 1.

### Documents

**3. The Hindi soybean guide and the Marathi onion guide have a broken text layer.**
Pulling text out of these PDFs gives scrambled Devanagari: vowel signs in the wrong place, and `(cid:N)` codes where characters should be. I checked with two different PDF libraries (pypdf and pdfplumber), and both garble it the same way.
Each extracted page gets a quick check (almost no text, or control characters in it). If it fails, the page is OCR'd with Tesseract instead. Each chunk records which method was used.

OCR made its own mistakes, and some were dangerous. With Hindi as the first language Tesseract read the digit 1 as 4, so "15 जून" became "45 जून" and "10 बजे" became "40 बजे". Putting English first fixed the digits. Then no single resolution got every product name: at 300 dpi "Tebucarb" came out as junk, and at 400 dpi "Endovane" (the banned one) did. The useful thing is that the broken text layer still has the right digits and the English product names; only the Devanagari is scrambled. So each OCR'd page of these two guides is checked against it: every number in the text layer has to show up in the OCR text as many times as it does there, and every English product name has to show up too. Each page is tried at 300 and then 400 dpi, and the reading that passes is kept. All three pages pass now, and the tests check this.

What the check doesn't cover: with English first, a few Hindi and Marathi words still come out as Latin junk ("सफ़ेद Herd! ज़्यादा", "चक्र WT"). The numbers, product names and section headings around them are right, so search still finds the right section, but the Devanagari isn't perfect. The scanned 2025 circular has nothing to check against; its numbers (45%, 35%, Rs 55,000 per acre, 5 acres) were checked by reading the OCR output.

**4. The 2025 drip subsidy circular is a scanned image, and it's out of date.**
There's no text in it at all, and the 2026 circular replaces it.
OCR'd so it's searchable, but marked as not current. It only comes up when someone explicitly asks about the old rules, and the answer says it's been replaced.

**5. The drip subsidy numbers only exist inside the PDFs.**
The 55% / 45% rates, the ₹60,000 per acre cap and the 5-acre limit aren't in any table. That clashes with the rule that every number in an answer must come from a table or feed.
When the documents are loaded, I pull these into a small rules table, noting the document, version and section. Subsidy amounts are then worked out in code.

### Orders

**6. Four orders say "delivered" on dates that haven't happened yet.**
O00012 (4 Dec), O00046 (2 Dec), O00061 (3 Dec) and O00065 (2 Dec) are all after 1 Dec.
Not trusted. The farmer is told delivery isn't confirmed yet and given the expected date.

**7. About 30 open orders are past their expected delivery date with no reason given.**
For example O00003, O00016 and O00031.
The answer says the order is late. It mentions the 7-day delivery policy and points the farmer to their field officer, who has to reply within 3 working days.

**8. F0001 has two DAP orders that don't fit together.**
O00003 (6 bags, paid by UPI) has said "dispatched" since 12 Nov, yet the Indore depot has had no DAP in stock. O90001 (4 bags, member credit) is waiting for the restock on 6 Dec.
The answer is about O90001, since it's the open order with an actual reason. It also mentions that O00003 still shows as dispatched and needs checking by the field officer.

**9. Some farmers bought pesticides that aren't listed for any crop they grow.**
- Quinathrin to F0024 (cotton/paddy)
- Tebucarb to F0031 and F0034 (turmeric/groundnut)
- Florimectin to F0035 and F0037

A past purchase is never treated as permission to use it. Dose advice only ever comes from `dose_limits.csv`.

**10. F0007 grows soybean and gram but ordered 10 kg of onion seed (₹24,000).**
Logged as odd. I don't use orders to guess what a farmer grows.

### Money

**11. Most of the ledger is filler.**
234 of the 239 rows just say "subsidy credit", "input purchase" and so on, with no detail. There are 63 "subsidy credit" rows, yet only one subsidy application has been approved, and none has been paid.
The ledger is used for balances only. Subsidy status comes from `subsidy_applications.csv`.

**12. A pending payment is already counted in the balance.**
F0001's ₹23,940 soybean payment (T00005) is marked "payment pending release", but it's already included in the ₹64,270 running balance.
The answer gives the balance and says clearly that ₹23,940 of it hasn't been paid out yet. That matches the member payments policy.

**13. F0001's soybean was bought at ₹4,560 a quintal, but the cooperative's rate is ₹5,400.**
That goes against the payments policy, which says the cooperative buys at its own procurement rate.
Logged. The assistant reports what the ledger says and doesn't recalculate it. Disputes go to the field officer.

**14. The cold storage amount due is the full rent, not the 25% advance.**
Booking B0001 (40 q × ₹125 × 3 months) shows ₹15,000 due, which is 100% of the rent. The booking policy says 25% is paid at booking.
The recorded amount is reported, along with the policy. Logged.

**15. One loan limit per acre is much higher than everyone else's.**
Almost every farmer gets ₹45,000 per acre. F0007 gets ₹62,500 and F0023 gets ₹60,000.
Logged as an outlier. The values are reported as recorded.

**16. Eight farmers have no loan at all.**
F0005, F0010, F0015, F0020, F0025, F0030, F0035 and F0040.
The assistant just says no KCC loan was found in their records. It doesn't guess.

### Insurance

**17. A wheat claim filed under the kharif season.**
CL0006 (F0006). Wheat is a rabi crop.
Logged. The answer only gives the claim's status.

### Reference data and people

**18. One of the banned-chemical aliases is very short.**
"endo" (for Endovane) appears inside ordinary words like "vendor".
Names are matched as whole words only, in both Devanagari and Latin script. There are tests for false alarms like "vendor".

**19. Some farmers' preferred language doesn't match their district.**
F0028 (Nalgonda) and F0038 (Erode) are set to Hindi, and four farmers are set to English.
The answer uses the language the farmer actually spoke. The profile is only a fallback.

**20. The README says staff.csv has 14 rows, but it has 13.**
Noted. I use the rows that are there.

### Weather and photos

**21. The forecast starts tomorrow, and most districts have no hourly rain.**
There's nothing for the rest of 1 Dec. Only Nashik has 3-hourly rain chances. Also, Nalgonda's wind on 7 Dec is 16 km/h, just over the 15 km/h spraying limit.
What I do about it:
- Questions about spraying tonight are told there's no forecast.
- The daily rain chance is used where hourly isn't given.
- The wind rule is checked as well as rain.

**22. The "clear" test photo is a drawing, not a real leaf.**
It's a green ellipse with orange dots. It's useful for testing the photo quality check, not for diagnosis.
It passes the quality check, and any diagnosis from it will be low confidence, so it goes to an expert. I'll use a real public soybean rust photo for the diagnosis question and record where it came from.

### The eval set

**23. One expected answer can be read two ways.**
Q047 expects "1720" for the onion trend. That's Lasalgaon's price on 5 Nov, and also the first week of November averaged (1715) and rounded.
I'll say which definition of the 4-week trend I use and show both numbers.

## Things I checked that turned out fine

- **Mandi prices:**
  - 14 mandi/commodity series of 26 trading days each, no Sundays and no future dates
  - min ≤ modal ≤ max on every row
  - the feed matches the table for all 13 other records
- **Depot stock:**
  - 8 depots × 15 items, with names and prices consistent across depots
  - every out-of-stock item has a restock date
- **Loans:** days overdue match the due dates.
- **Ledger:** the running balances add up.
- **Insurance:** approved amounts equal sum insured × loss %.
- **Field officers:** every farmer's field officer covers that farmer's village.
- **Chemicals:**
  - dose limits only exist for approved chemicals
  - no alias points to two different chemicals
