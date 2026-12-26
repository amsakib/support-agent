# Phase 7: Submission

**Sunday, around work. Send by 2 PM.** The deadline is 5 PM. No new features today, only fixes.

## Before you start

```bash
git status               # nothing uncommitted
make check
curl https://<subdomain>/health
```

**Exists:** the live system, the reports in `reports/`, five documents in `deliverables/`, `docs/ai-log.md`.

## Steps

### 1. The README on a clean copy

Clone into a new folder and follow it with a clock running, without an OpenRouter or Langfuse key, using the fake model. It must take less than 10 minutes. It must contain:

- how to run it, and how to send the sample lines
- the recipe for killing a refund and seeing it recover
- links to the live URL, reports, documents and the broken pull request
- assumptions, above all Aurora's two policy versions
- known gaps, first of all that the demo webhook believes the sender's number, and that only Bangladeshi numbers are accepted
- AI tools used, with a link to where they were wrong

### 2. Nothing private in the history

Search the **whole** Git history for keys and personal data, not only the current files. The string `sk_live_REPLACE_ME_EXAMPLE` in `data-pack/pr/refund.py` is the client's example and may stay. If a real key is found, replace the key first, then deal with the history.

Then make the repository public, or invite the reviewers. This is the author's click.

### 3. The live site

Reset the demo. From another network, such as a phone: send all sample lines, approve a refund, open the details of a reply in its conversation. Check that the OpenRouter credit lasts until 3 January.

### 4. The video, 5 minutes at most

| Time | Show |
|---|---|
| 0:00 | The problem in one sentence, and the rule "the agent decides what to try, code decides what is allowed" |
| 0:30 | A Banglish question, then another brand's order being refused |
| 1:30 | A refund above BDT 2,000, approved on the page |
| 2:30 | **The failure case:** kill the worker in the middle of a refund with the README's recipe ["Kill it"](../../README.md#kill-it), restart it, one refund at the provider |
| 4:00 | Evaluation result, what still fails, and what comes next |

Practise once. Prepare the terminal and the pages before recording. No keys, tokens or private tabs on screen.

### 5. The email

A reply to the email that brought the assignment, sent by the author.

- [ ] Repository link that opens for someone outside the account
- [ ] Live URL, with a login for the staff pages
- [ ] Evaluation and load test reports
- [ ] Postmortem and the four Part B documents
- [ ] Video link that opens without an account
- [ ] AI tools used and where they were wrong
- [ ] A plain note that the demo's webhook is open, and why

## Done when

Someone else has opened every link in the email, before it is sent.

## Until 3 January

Keep the live URL up, and open `/health` by hand once a day. After that, delete the server and its fixed IP, so nothing is charged, and remove the DNS record.
