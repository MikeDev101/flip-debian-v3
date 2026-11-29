# t9rules: T9 editing rules + personal words

C99, bounded, no daemon; layer over `build/input/t9.c`. Test: `gcc -std=c99 -D_DEFAULT_SOURCE test_t9rules.c
t9rules.c && ./a.out` (24 checks, ASan/UBSan clean).

| Hook in shell.c | Call |
|---|---|
| `pred_capital` (today: only `.!?\n`) | `t9r_caps(text, cursor)`: Android sentence-caps (quotes/brackets, paragraph, no caps after "e.g.") |
| multi-tap `abc`↔`Abc` | after a space/newline: `tmode = t9r_caps(...) ? M_Abc : M_abc` when the user is in sentence mode |
| key 0 inserts a space | if `t9r_double_space(text, cursor, now, last_space)` → delete 1 char, insert `". "` (skip numeric/password fields) |
| message sent | `t9r_learn_text(user, body)` then `t9r_save(user)` (not for password fields, never for received text) |
| contacts loaded/changed | `t9r_set_names(user, names, n)` from `fc_at(...)->name` |
| `t9_digit` / `t9_next` | show `t9r_candidates(user, prediction.digits, ...)` first, then the engine's choices (skip duplicates) |
| Settings › Language & input | "Clear learned words" → `t9r_clear` + `t9r_save` |

Store: `/var/lib/flip/t9-user.tsv` (count, word; ≤ 2000 words, least-used evicted; atomic 0600 writes). Learned only
from messages you send; emails, URLs, codes and words with digits are skipped. Nothing leaves the phone.
