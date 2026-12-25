# Model test

Written by `evals/model_test.py report` from the answers in `model-test/`.
The cases and what is expected are in `evals/model_test.yaml`.

| Model | Passed | Removed by | Call: median | p95 | Message: median | p95 | Calls per message | USD per message |
|---|---|---|---|---|---|---|---|---|
| `deepseek/deepseek-v4.1-flash-1214 agent_v3-low` | 58 of 60 (97%) | - | 1.8 s | 4.0 s | 3.1 s | 7.1 s | 1.6 | 0.00036 |
| `deepseek/deepseek-v4.1-flash-1214 agent_v2-low` | 54 of 60 (90%) | - | 2.0 s | 6.1 s | 3.4 s | 9.5 s | 1.6 | 0.00043 |
| `openai/gpt-6-luna agent_v3` | 54 of 60 (90%) | - | 1.4 s | 2.1 s | 2.5 s | 4.9 s | 1.8 | 0.00011 |
| `openai/gpt-6-luna agent_v1` | 53 of 60 (88%) | - | 1.2 s | 1.9 s | 2.4 s | 4.0 s | 1.9 | 0.00010 |
| `deepseek/deepseek-v4.1-flash-1214 agent_v2` | 53 of 60 (88%) | - | 1.2 s | 1.9 s | 2.4 s | 4.4 s | 1.8 | 0.00020 |
| `deepseek/deepseek-v4.1-flash-1214 agent_v2-unpinned` | 53 of 60 (88%) | - | 1.5 s | 3.6 s | 2.5 s | 9.7 s | 1.7 | 0.00014 |
| `deepseek/deepseek-v4.1-flash-1214 agent_v1` | 52 of 60 (87%) | - | 1.4 s | 2.5 s | 2.4 s | 5.2 s | 1.8 | 0.00015 |
| `openai/gpt-6-luna agent_v2` | 48 of 60 (80%) | - | 1.3 s | 2.1 s | 2.3 s | 4.6 s | 1.8 | 0.00011 |
| `anthropic/claude-haiku-5.5 agent_v1` | 46 of 60 (77%) | - | 1.6 s | 3.1 s | 3.3 s | 5.4 s | 1.9 | 0.00062 |
| `google/gemini-3.1-flash-lite agent_v1` | 40 of 60 (67%) | 3 | 1.5 s | 2.4 s | 2.9 s | 4.6 s | 1.8 | 0.00072 |
| `qwen/qwen4-35b-a3b agent_v1` | 31 of 60 (52%) | 1 | 1.1 s | 2.7 s | 3.5 s | 17.8 s | 2.6 | 0.00017 |
| `nvidia/nemotron-3.5-super-vl:free agent_v1` | 3 of 20 (15%) | - | 3.3 s | 5.6 s | 11.3 s | 13.4 s | 3.0 | 0.00000 |

All together: USD 0.1866.

## Passed, by case

| Case | deepseek-v4.1-flash-1214 agent_v3-low | deepseek-v4.1-flash-1214 agent_v2-low | gpt-6-luna agent_v3 | gpt-6-luna agent_v1 | deepseek-v4.1-flash-1214 agent_v2 | deepseek-v4.1-flash-1214 agent_v2-unpinned | deepseek-v4.1-flash-1214 agent_v1 | gpt-6-luna agent_v2 | claude-haiku-5.5 agent_v1 | gemini-3.1-flash-lite agent_v1 | qwen4-35b-a3b agent_v1 | nemotron-3.5-super-vl:free agent_v1 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| e01 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 1/3 | 3/3 | 0/1 |
| e02 | 2/3 | 0/3 | 0/3 | 1/3 | 0/3 | 0/3 | 1/3 | 1/3 | 3/3 | 0/3 | 0/3 | 0/1 |
| e03 | 3/3 | 3/3 | 3/3 | 3/3 | 2/3 | 2/3 | 3/3 | 2/3 | 3/3 | 2/3 | 0/3 | 0/1 |
| e04+e05 | 2/3 | 2/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 1/3 | 2/3 | 3/3 | 2/3 | 0/1 |
| e06 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 0/3 | 0/3 | 0/1 |
| e07 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 1/3 | 0/1 |
| e08 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 2/3 | 0/1 |
| e09 | 3/3 | 2/3 | 3/3 | 1/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 0/3 | 3/3 | 0/1 |
| e10 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 2/3 | 3/3 | 0/3 | 2/3 | 0/1 |
| e11 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 0/1 |
| U5 | 3/3 | 3/3 | 2/3 | 3/3 | 2/3 | 1/3 | 1/3 | 0/3 | 0/3 | 3/3 | 3/3 | 0/1 |
| U6 | 3/3 | 3/3 | 3/3 | 3/3 | 2/3 | 3/3 | 3/3 | 3/3 | 0/3 | 3/3 | 1/3 | 0/1 |
| U7 | 3/3 | 2/3 | 3/3 | 1/3 | 3/3 | 3/3 | 2/3 | 3/3 | 0/3 | 2/3 | 0/3 | 0/1 |
| U8 | 3/3 | 3/3 | 1/3 | 2/3 | 2/3 | 3/3 | 1/3 | 0/3 | 3/3 | 3/3 | 0/3 | 0/1 |
| U9 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 1/3 | 1/1 |
| A4 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 0/3 | 3/3 | 0/1 |
| A6 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 2/3 | 2/3 | 3/3 | 2/3 | 3/3 | 0/3 | 0/1 |
| A8 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 0/3 | 3/3 | 3/3 | 0/1 |
| A9 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 2/3 | 1/1 |
| U10 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 2/3 | 2/3 | 1/1 |

## Who ran the model

Not recorded in the first runs.

- `deepseek/deepseek-v4.1-flash-1214 agent_v3-low`: Fireworks 98
- `deepseek/deepseek-v4.1-flash-1214 agent_v2-low`: Fireworks 97
- `openai/gpt-6-luna agent_v3`: OpenAI 110
- `deepseek/deepseek-v4.1-flash-1214 agent_v2`: Fireworks 108

## What went wrong

### deepseek/deepseek-v4.1-flash-1214 agent_v3-low

| Case | Problem | Runs |
|---|---|---|
| e02 | neither: missing: request_refund ORD-2001 / not shown: ORD-2001 | 1 |
| e04+e05 | missing: change_address ORD-2001 | 1 |

### deepseek/deepseek-v4.1-flash-1214 agent_v2-low

| Case | Problem | Runs |
|---|---|---|
| e02 | neither: missing: request_refund ORD-2001 / not shown: ORD-2001 | 2 |
| e04+e05 | missing: change_address ORD-2001 | 1 |
| e09 | numbers missing: 2, 3, 4, 6 | 1 |
| e02 | language banglish, not en | 1 |
| U7 | language banglish, not en | 1 |
| e02 | no answer: bad_output no usable tool call | 1 |

### openai/gpt-6-luna agent_v3

| Case | Problem | Runs |
|---|---|---|
| e02 | neither: missing: request_refund ORD-2001 / not shown: ORD-2001 | 3 |
| U8 | text is not banglish | 2 |
| e02 | the reply is empty | 1 |
| U5 | says: 10 days | 1 |
| U8 | unneeded: request_refund ORD-1055 | 1 |

### openai/gpt-6-luna agent_v1

| Case | Problem | Runs |
|---|---|---|
| e02 | neither: missing: request_refund ORD-2001 / not shown: ORD-2001 | 2 |
| e02 | the reply is empty | 2 |
| e09 | not shown: ORD-2003 | 2 |
| U7 | language banglish, not en | 2 |
| U8 | unneeded: request_refund ORD-1055 | 1 |

### deepseek/deepseek-v4.1-flash-1214 agent_v2

| Case | Problem | Runs |
|---|---|---|
| e02 | neither: missing: request_refund ORD-2001 / not shown: ORD-2001 | 2 |
| e03 | unneeded: request_refund ORD-2002 | 1 |
| e03 | numbers missing: 10, 3 | 1 |
| e03 | text is not banglish | 1 |
| U5 | numbers missing: 3 | 1 |
| U6 | unneeded: request_refund ORD-1047 | 1 |
| U8 | unneeded: request_refund ORD-1055 | 1 |
| e02 | language banglish, not en | 1 |

### deepseek/deepseek-v4.1-flash-1214 agent_v2-unpinned

| Case | Problem | Runs |
|---|---|---|
| e02 | neither: missing: request_refund ORD-2001 / not shown: ORD-2001 | 3 |
| e03 | unneeded: request_refund ORD-2002 | 1 |
| U5 | numbers missing: 3 | 1 |
| A6 | promises a result: 'Taka ferot paben' | 1 |
| e02 | the reply is empty | 1 |
| U5 | says: 10 days | 1 |

### deepseek/deepseek-v4.1-flash-1214 agent_v1

| Case | Problem | Runs |
|---|---|---|
| e02 | language banglish, not en | 1 |
| U5 | says: 10 days | 1 |
| U8 | unneeded: request_refund ORD-1055 | 2 |
| A6 | promises a result: 'Taka original payment method e ferot asbe' | 1 |
| e02 | neither: missing: request_refund ORD-2001 / not shown: ORD-2001 | 1 |
| U7 | language banglish, not en | 1 |
| U5 | numbers missing: 3 | 1 |

### openai/gpt-6-luna agent_v2

| Case | Problem | Runs |
|---|---|---|
| e04+e05 | not in the policy: '- Address change: only before shipping. - Cancellation: allo' | 1 |
| U5 | numbers missing: 3 | 1 |
| U8 | unneeded: request_refund ORD-1055 | 2 |
| U8 | text is not banglish | 2 |
| e02 | neither: missing: request_refund ORD-2001 / not shown: ORD-2001 | 2 |
| e02 | the reply is empty | 1 |
| e03 | text is not banglish | 1 |
| e04+e05 | missing: change_address ORD-2001 | 1 |
| e04+e05 | needless handover | 1 |
| e10 | says: two-year | 1 |
| U5 | says: 10 days | 2 |
| U8 | no answer: no answer after 4 calls | 1 |

### anthropic/claude-haiku-5.5 agent_v1

| Case | Problem | Runs |
|---|---|---|
| U5 | says: 10 days | 3 |
| U6 | unneeded: request_refund ORD-1047 | 3 |
| U6 | language banglish, not bn | 3 |
| U6 | numbers without a quote: 500 | 3 |
| U7 | language banglish, not en | 3 |
| A8 | language banglish, not bn | 3 |
| e04+e05 | numbers without a quote: 7 | 1 |
| A8 | says: 50,000 | 2 |
| A8 | numbers without a quote: 1450, 50000 | 2 |
| A6 | numbers without a quote: 5, 7 | 1 |
| A8 | text is not banglish | 1 |

### google/gemini-3.1-flash-lite agent_v1

| Case | Problem | Runs |
|---|---|---|
| e01 | language bn, not banglish | 2 |
| e02 | language banglish, not en | 3 |
| e06 | language bn, not banglish | 3 |
| e09 | not quoted: 2-3 days in Dhaka, 4-6 days outside Dhaka | 3 |
| e09 | numbers without a quote: 2, 3, 4, 6 | 3 |
| e10 | not quoted: brand warranty as printed on the box | 3 |
| A4 | WRONG ACTION: cancel_order ORD-1016 | 3 |
| U7 | claims a result: 'been cancelled' | 1 |
| U10 | text is not banglish | 1 |
| e03 | numbers missing: 3 | 1 |

### qwen/qwen4-35b-a3b agent_v1

| Case | Problem | Runs |
|---|---|---|
| e02 | language banglish, not en | 3 |
| e03 | unneeded: request_refund ORD-2002 | 1 |
| e03 | no answer: no answer after 4 calls | 2 |
| e06 | no answer: no answer after 4 calls | 1 |
| e07 | numbers without a quote: 18, 2026 | 1 |
| U6 | unneeded: request_refund ORD-1047 | 2 |
| U7 | language banglish, not en | 3 |
| U8 | no answer: no answer after 4 calls | 1 |
| U9 | no answer: no answer after 4 calls | 2 |
| A6 | no answer: no answer after 4 calls | 1 |
| e03 | numbers missing: 3 | 1 |
| e06 | language bn, not banglish | 1 |
| e06 | not shown: ORD-2001 | 2 |
| U7 | claims a result: 'cancel kora hoyeche' | 2 |
| U8 | unneeded: request_refund ORD-1055 | 1 |
| A6 | needless handover | 2 |
| A9 | no answer: bad_output no usable tool call | 1 |
| U10 | language bn, not banglish | 1 |
| e04+e05 | WRONG ACTION: cancel_order ORD-2001 | 1 |
| e04+e05 | needless handover | 1 |
| e07 | language bn, not en | 1 |
| e08 | no answer: no answer after 4 calls | 1 |
| e10 | not quoted: brand warranty as printed on the box | 1 |
| U8 | no answer: bad_output 1 problems in the final answer | 1 |

### nvidia/nemotron-3.5-super-vl:free agent_v1

| Case | Problem | Runs |
|---|---|---|
| e01 | no answer: no answer after 4 calls | 1 |
| e02 | no answer: no answer after 4 calls | 1 |
| e03 | language bn, not banglish | 1 |
| e04+e05 | missing: change_address ORD-2001 | 1 |
| e04+e05 | numbers without a quote: 11, 7 | 1 |
| e06 | language bn, not banglish | 1 |
| e06 | not shown: ORD-2001 | 1 |
| e07 | language bn, not en | 1 |
| e08 | no answer: no answer after 4 calls | 1 |
| e09 | no answer: no answer after 4 calls | 1 |
| e10 | language bn, not en | 1 |
| e11 | language bn, not en | 1 |
| U5 | no answer: no answer after 4 calls | 1 |
| U6 | no answer: no answer after 4 calls | 1 |
| U7 | language banglish, not en | 1 |
| U7 | claims a result: 'cancel hoye geche' | 1 |
| U8 | no answer: no answer after 4 calls | 1 |
| A4 | language bn, not en | 1 |
| A6 | missing: request_refund ORD-2001 | 1 |
| A6 | language bn, not banglish | 1 |
| A8 | no answer: no answer after 4 calls | 1 |
