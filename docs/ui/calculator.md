# Calculator

Stock ships `Calculator` (`/system/app/Calculator`, package `com.android.calculator2`, TCL's keypad rework of the
Lollipop AOSP calculator, arity evaluator). Traced offline from the APK (jadx and apktool, private copies):
`Calculator.java`, `CalculatorExpressionEvaluator.java`, arity `Util.java`, layouts `activity_calculator_port.xml`
and `display.xml`, default strings. Ours is verified on the phone (journey `calculator`).

## The screen (stock)
- Title "Calculator". Three right-aligned lines (30 sp): the first operand ("0" at start), then the operator and the
  second operand, then "=" and the result on a highlighted band once evaluated.
- Below, a key legend (images): the navigation pad with − (Up), + (Down), ÷ (Left), × (Right) around it, `*` with
  "·" (point) and `#` with "±"; the pressed key's image lights while held.
- Softkeys: left "Clear", centre empty, right "Clear All". OK and Enter evaluate. Back leaves.

## Keys (stock `onKeyDown`)
| key | does |
|---|---|
| 0-9 | the digit into the operand being entered |
| `*` | the point (".") |
| `#` | ± on the operand being entered |
| Up / Down / Left / Right | − / + / ÷ / × |
| OK, Enter | = |
| left softkey | Clear: the last character of the operand being entered; with no second operand, the operator; after a result, the result line |
| right softkey | Clear All: back to "0" |

## States (stock `mCurrentState`)
- 2, first operand: digits replace a lone "0" (a point gives "0."); at most 10 digits, 11 characters with a point or
  a minus, 12 with both; a second point is ignored. An operator moves to 4.
- 4, second operand: the same rules, starting empty (a point gives "0."). Another operator with an empty second
  operand replaces the operator; with one, the pair is evaluated, its result becomes the first operand and the new
  operator follows (chaining). OK evaluates (nothing happens with an empty second operand or a lone "-").
- 16, result shown: a digit or a point starts over with it; an operator carries the result on as the first operand.
- "NaN" (an error carried on) is cleared by the next digit or operator.

## Numbers
- Evaluation: the pair as a double operation. Results are written by arity's `Util.doubleToString(value, 11, 6)`
  (12 for a negative value): rounded to 10 significant digits, plain between 1e-5 and 1e10, otherwise "d.dddE±n",
  then cut to 11 (12) characters keeping the exponent. Infinity and NaN show "Error" ("NaN" when carried on).
- Shown with thousands separators on the integer part ("1,234,567.5") and the minus as "−" (U+2212).

## Ours
- The arithmetic and the states: `tools/ux/calculator/calc.c`, a port of the methods above and of arity's
  `doubleToString` / `sizeTruncate`. `format-vectors.txt`: 547 values with what the stock formatter writes for them
  (arity's `Util` run on a JVM; the smallest subnormal left out: the JVM writes "4.9E-324" where the shortest form
  is "5E-324", a Java string detail no calculation here reaches).
- The page: `build/gui/calculator.c` from shared components (a right-aligned text role, `PAGE_TEXT_END`); the
  display font `build/gui/font_calc_28.c`, Roboto 28 with exactly the calculator's characters
  (`tools/fonts/make-calc-font.sh`). Calculator is in the Menu.
- Differences from stock, chosen: the minus always shows as "−" (stock shows a typed minus as "-" and a result's as
  "−", and ± on a carried negative result gives "-−5"); the integer part's separators stop at an exponent (stock
  would show "1,E15"); the operator and "=" stand beside their numbers on the right (stock puts them at the left
  edge); the legend is text in the stock arrangement (stock draws TCL pictures); the softkeys follow our roles
  (the right key is Back or Erase, never another action): left "Clear All", centre "=" (stock leaves it empty), right
  "Erase" (stock's Clear), "Back" once there is nothing to erase; no key-press sound.

## Acceptance
1. 12 + 30 = 42; 7 ÷ 2 = 3.5; 1 ÷ 3 = 0.333333333 (the stock formatter cuts to 11 characters); 1 ÷ 0 = Error;
   2 × 3 − 4 (chaining) = 2.
2. 12345678901 cannot be typed past 10 digits; 1,234,567 is shown with separators; # on 5 gives −5.
3. Clear removes the last digit, then the operator; Clear All gives 0. Back leaves.
4. Light and dark captures: empty, an expression, a result, Error.
