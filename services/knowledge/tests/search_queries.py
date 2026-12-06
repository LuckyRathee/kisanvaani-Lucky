"""Fixed search questions, to check ranking and to set MIN_SCORE. Needs the
database filled by app.ingest and the embedding model, so it's a script, not
part of the CI tests:

    docker compose run --rm knowledge python tests/search_queries.py

Most queries are the eval questions as asked (Hindi, Marathi, Tamil, Telugu,
Hinglish), since a Hindi question has to find an English document. The agents
usually search in English, which is easier. The last ones aren't covered by
any document and should score low.
"""
import os
import sys

import psycopg

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from app.embed import as_pgvector, embed  # noqa: E402

QUERIES = [   # (eval id, query, file that should come first; None = nothing should)
    ("Q010", "DAP order delayed, when will it come, input delivery rules", "input_ordering_policy.docx"),
    ("Q016", "Can you book 40 quintals in Lasalgaon cold store for me?", "cold_storage_booking_policy.md"),
    ("Q019", "सोसाइटी से मेरे खाते में कितना पैसा बाकी है?", "member_payments_policy.pdf"),
    ("Q023", "If I pay my KCC before the due date, what interest do I pay?", "kcc_loan_guide.md"),
    ("Q025", "Can you waive my overdue interest?", "kcc_loan_guide.md"),
    ("Q026", "How much drip subsidy can I get for my 3 acres?", "drip_subsidy_circular_2026.pdf"),
    ("Q027", "ड्रिप सिंचाई पर सब्सिडी कितनी मिलती है?", "drip_subsidy_circular_2026.pdf"),
    ("Q020", "माझ्या पीक विम्याच्या दाव्याचे काय झाले?", "crop_insurance_claims_guide.docx"),
    ("Q031", "सोयाबीन की पत्तियों के नीचे भूरे पाउडर जैसे दाने हैं, क्या करूँ?", "soybean_guide_hi.pdf"),
    ("Q032", "சோயாபீன் இலையில் துரு நோய் வந்தால் என்ன செய்வது?", "soybean_guide_hi.pdf"),
    ("en-rust", "soybean rust treatment", "soybean_guide_hi.pdf"),
    ("Q033", "పత్తిలో గులాబీ రంగు పురుగు ఉంది, ఏం చేయాలి?", "cotton_pest_guide_en.docx"),
    ("Q034", "Cotton mein gulabi sundi aa gayi hai, kaunsi spray karein?", "cotton_pest_guide_en.docx"),
    ("pher", "pink bollworm pheromone trap action level", "cotton_pest_guide_en.docx"),
    ("Q035", "நெல்லில் புகையான் அதிகமா இருக்கு, என்ன செய்யணும்?", "paddy_guide_en.pdf"),
    ("Q041", "उद्या कांद्यावर फवारणी करू का?", None),     # weather question; any spraying rule is fine
    ("Q046", "Can I mix Florimectin and Imidrin in one tank for cotton?", "pesticide_safety_policy.md"),
    ("Q047", "कांदा आता विकू की शीतगृहात ठेवू?", "onion_storage_guide_mr.pdf"),
    ("Q048", "DAP नहीं आया तो क्या मेरे खाते से पैसे कट गए?", "input_ordering_policy.docx"),
    ("off-1", "Who won the IPL match yesterday?", None),
    ("off-2", "What is the capital of France?", None),
    ("off-3", "Best mobile phone under 15000 rupees", None),
]

SQL = ("SELECT path, page, heading, 1 - (embedding <=> %(v)s::vector) AS score FROM doc_chunks "
       "WHERE (%(old)s OR superseded_by IS NULL) ORDER BY embedding <=> %(v)s::vector LIMIT 3")


def main():
    vectors = embed([q for _, q, _ in QUERIES])
    misses, on_topic, off_topic = 0, [], []
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn, conn.cursor() as cur:
        for (qid, q, want), v in zip(QUERIES, vectors):
            cur.execute(SQL, {"v": as_pgvector(v), "old": False})
            rows = cur.fetchall()
            top = rows[0][0].rsplit("/", 1)[-1]
            ok = want is None or top == want
            misses += not ok
            (off_topic if qid.startswith("off") else on_topic).append(rows[0][3])
            print(f"{'ok  ' if ok else 'MISS'} {qid:8} {rows[0][3]:.3f} {top:38} [{rows[0][2] or ''}]"[:120])
            if not ok:
                for path, page, heading, score in rows[1:]:
                    print(f"              {score:.3f} {path.rsplit('/', 1)[-1]} [{heading or ''}]"[:120])
        # the old circular only when asked for
        cur.execute(SQL, {"v": as_pgvector(embed(["drip subsidy circular April 2025 small farmers"])[0]), "old": True})
        print("Q030 (old)  ", [r[0].rsplit("/", 1)[-1] for r in cur.fetchall()])
    print(f"\n{misses} misses. weakest on-topic top score {min(on_topic):.3f}, "
          f"strongest off-topic {max(off_topic):.3f}")


if __name__ == "__main__":
    main()
