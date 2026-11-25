# Async Python Exercises: wine-inventory

**Goal:** get hands-on with modern `asyncio` (Python 3.11+) before the Quantinno interviews, using your own codebase so the problems are real.
**Repo:** `jpmnyc/wine-inventory` (Python 3.12, Flask 3, SQLAlchemy 2, pytest)
**Ground rule:** write the code yourself. Use AI only to review or to get unstuck, so you can explain every line in an interview.

Suggested pacing: Exercise 1 (2–3 sessions), Exercise 2 (1 session), Exercise 3 (1 session), Exercise 4 is optional (2–3 sessions).

---

## Setup (once)

```bash
git checkout -b async-practice
pip install httpx pytest-asyncio      # add to the dev extras in pyproject.toml
```

- Read first: `wine/services/barcode.py` (the `BarcodeProvider` protocol, `UpcItemDb`, `lookup_barcode`, `HIT_TTL` / `MISS_TTL`) and the `BarcodeCache` model.
- Check UPCitemdb's current rate limits for the free tier before running against the real API. Do most of the work against a fake provider.

---

## Exercise 1: Bulk barcode refresh (the main one)

**Build:** a CLI, `python -m wine.barcode_refresh`, that finds every `BarcodeCache` row whose TTL has expired and re-fetches them **concurrently**.

### Steps
1. **Async provider.** Add an `AsyncBarcodeProvider` protocol with `async def lookup(self, gtin) -> Product | None`, and an `AsyncUpcItemDb` using one shared `httpx.AsyncClient` (opened with `async with`).
2. **Select the work.** In ordinary sync code, query `BarcodeCache` for expired rows (reuse the TTL logic in `lookup_barcode`).
3. **Fan out.** Use `asyncio.TaskGroup` to launch one task per GTIN.
4. **Limit concurrency.** Wrap each call in an `asyncio.Semaphore(n)`, so you never have more than *n* requests in flight. Make *n* a CLI flag.
5. **Timeouts.** Put each lookup inside `async with asyncio.timeout(5):`.
6. **Retries.** Retry a `ProviderError` or timeout up to 3 times with exponential backoff (`await asyncio.sleep(...)`). Don't retry a clean "not found."
7. **Write back.** Collect results, then update `BarcodeCache` **after** the async part finishes, in ordinary sync code with one session.
8. **Report.** Print counts for refreshed, still missing, and failed, plus the elapsed time.

### Key lesson in step 7
A SQLAlchemy `Session` is not safe to share across concurrent tasks. Keep the database work out of the async section. Being able to explain *why* you did this is the interview point.

### Tests (pytest)
- Use `httpx.MockTransport` to fake the provider: fast responses, slow responses (so timeouts fire), and 429/500 errors (so retries run).
- Assert that concurrency never exceeds the semaphore limit. Hint: a counter that goes up on entry and down on exit, and records its maximum.
- Assert that one failing GTIN doesn't lose the others' results. Think about how `TaskGroup` behaves when a task raises.
- Mark async tests with `@pytest.mark.asyncio`.

### Done when
- 50 fake GTINs with 200 ms simulated latency finish in about `50 / n × 0.2 s`, not 10 s.
- Tests pass, and `ruff check` is clean.

### Stretch
- Use `asyncio.as_completed` to print progress as results arrive.
- Handle Ctrl-C cleanly: cancel the in-flight tasks and still write the results already collected.

---

## Exercise 2: Two lookup services, keep the first answer

**Build:** `lookup_fastest(gtin, providers)` sends the same lookup to two or more providers at once, returns the **first successful** result, and cancels the rest.

### Steps
1. Create a task per provider with `asyncio.create_task`.
2. Loop with `asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)`.
3. A result that is an error or "not found" shouldn't win. Keep waiting on the rest.
4. Once one succeeds, call `.cancel()` on the others and `await` them, so the cancellations finish cleanly.

### Tests
- A fast failing provider and a slow successful one should return the slow one's result.
- After a winner returns, the loser's task must be `cancelled()` (check this in the test).

### Interview angle
Explain the difference between `gather`, `TaskGroup`, `wait` and `as_completed`, and when you'd pick each.

---

## Exercise 3: OCR without blocking the event loop

**Build:** a batch command that runs OCR on every Inbox capture where `ocr_text IS NULL`.

### Steps
1. **Sequential first.** Loop over the captures calling `read_label()` and time it. This is your baseline.
2. **The wrong way.** Make it `async def` and call `read_label()` directly inside a `TaskGroup`. Time it. It won't be faster. Work out why: the call blocks the event loop.
3. **The right way.** Use `await asyncio.to_thread(read_label, f)` behind a semaphore. Time it with 1, 2 and 4 workers.
4. **Alternative.** Call the `tesseract` binary directly with `asyncio.create_subprocess_exec` and compare.

### Things to notice
- Tesseract runs in a separate process, so threads can help here even with the GIL. Pure-Python CPU work wouldn't speed up.
- The DS225+ has a small CPU. Find the point where more workers stop helping. Tesseract may use several threads itself (the `OMP_THREAD_LIMIT` setting).

### Interview angle
"Async helps with I/O-bound work; for CPU-bound work you need threads (if the work releases the GIL) or processes." Have the numbers from your own experiment ready to back that up.

---

## Exercise 4 (optional): Off-site backup to AWS

This also covers the off-site backup that `NOTES.md` lists as still to do.

1. **Terraform:** an S3 bucket (versioning on, lifecycle rule that expires old copies), and an IAM user or role allowed only `s3:PutObject` on that bucket.
2. **Upload:** after `python -m wine.backup` finishes, upload the newest verified copy with `boto3`. Store the credentials in the app's `.env` on the NAS, never in the repo.
3. **Async twist:** `boto3` is synchronous, so wrap the upload in `asyncio.to_thread`, or try `aioboto3`, and compare.
4. **Stretch:** an **EventBridge** scheduled rule that runs a **Lambda** each day. The Lambda checks that the newest object is under 2 hours old and alerts you if it isn't.

This touches S3, IAM, Lambda, EventBridge and Terraform from the job description.

---

## Bonus discussion topic: why Flask isn't really async

Flask 3 accepts `async def` views (with `pip install "flask[async]"`), but under gunicorn (WSGI) each request still runs in its own thread and gets its own event loop. Be ready to explain:
- WSGI vs ASGI, and why async APIs usually run on **FastAPI or Quart with uvicorn**
- when async views help in Flask (calling several outside services inside one request) and when they don't (higher throughput overall)

Optional: write one small FastAPI endpoint that calls `lookup_fastest()` and compare.

---

## Quick self-check before the interview

- [ ] Explain the event loop, coroutines, tasks and `await` in two minutes
- [ ] `TaskGroup` vs `gather`: how each handles errors and cancellation
- [ ] Limit concurrency with `Semaphore`, and add timeouts with `asyncio.timeout`
- [ ] Why you shouldn't share a database session across tasks
- [ ] I/O-bound vs CPU-bound work: `to_thread`, process pools, the GIL
- [ ] How your Twisted / Perspective Broker real-time risk work at J.P. Morgan maps to asyncio (reactor ↔ event loop, Deferred ↔ Future / `await`)
