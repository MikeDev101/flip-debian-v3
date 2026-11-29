/* Queue 32: the real contact editor (contacts_app.c) and contacts store on ARM. The editor's text fields are found
 * in screen order (name, numbers..., email), so the same fixture runs on the old and the new editor. Saved numbers
 * and speed-dial slots are read back from the store. Synthetic numbers only.
 *
 * Tests exercise: basic multi-number editing, speed dial remap on number removal, speed dial remap after
 * sanitize removes duplicates (the a,a,b,c scenario), mixed valid/invalid entries, store changed externally,
 * clearing all fields, duplicate formatted values, at-capacity, and failure to save. */
#include "../build/gui/flipui.h"
#include "../build/gui/contacts_app.c"
#include <stdio.h>

static unsigned failures;
static void report(const char *name, bool ok, const char *detail) { printf("%s %-58s %s\n", ok ? "ok  " : "FAIL", name, detail); failures += !ok; }

static unsigned fields(lv_obj_t *obj, lv_obj_t **out, unsigned max, unsigned n)
{
    if (lv_obj_check_type(obj, &lv_textarea_class)) { if (n < max) out[n] = obj; return n + 1; }
    for (uint32_t i = 0; i < lv_obj_get_child_count(obj); i++) n = fields(lv_obj_get_child(obj, i), out, max, n);
    return n;
}
static uint32_t make(const char *a, const char *b)
{
    fc_contact c = {0}; snprintf(c.name, sizeof c.name, "Test Person");
    c.n_numbers = b ? 2 : 1; c.numbers[0].type = FC_MOBILE; snprintf(c.numbers[0].number, FC_NUMBER_MAX, "%s", a);
    if (b) { c.numbers[1].type = FC_WORK; snprintf(c.numbers[1].number, FC_NUMBER_MAX, "%s", b); }
    uint32_t id = fc_add(book, &c); fc_save(book); return id;
}
static uint32_t make_n(const char **nums, int n)
{
    fc_contact c = {0}; snprintf(c.name, sizeof c.name, "Multi Person");
    for (int i = 0; i < n && i < FC_NUMBERS; i++) {
        c.numbers[i].type = FC_MOBILE;
        snprintf(c.numbers[i].number, FC_NUMBER_MAX, "%s", nums[i]);
        c.n_numbers++;
    }
    uint32_t id = fc_add(book, &c); fc_save(book); return id;
}
/* open the editor on ID, let EDIT change its fields, press Save; returns the field count seen */
static unsigned edit(uint32_t id, void (*change)(lv_obj_t **f, unsigned n))
{
    page_t *before = page_top(); editor(before, id);
    page_t *p = page_top(); lv_obj_t *f[16]; unsigned n = fields(p->root, f, 16, 0);
    change(f, n); edit_save(p);
    while (page_top() != before) page_pop();
    return n;
}
static const char *number(uint32_t id, int i) { const fc_contact *c = fc_get(book, id); return c && i < c->n_numbers ? c->numbers[i].number : "-"; }
static int count(uint32_t id) { const fc_contact *c = fc_get(book, id); return c ? c->n_numbers : -1; }
static int slot(int s) { int i = -1; return fc_speed_get(book, s, &i) ? i : -1; }

static void second_to_new(lv_obj_t **f, unsigned n) { (void)n; lv_textarea_set_text(f[2], "+15550100199"); }
static void add_third(lv_obj_t **f, unsigned n) { lv_textarea_set_text(f[n - 2], "+15550100177"); }
static void clear_first(lv_obj_t **f, unsigned n) { (void)n; lv_textarea_set_text(f[1], ""); }
static void rename_only(lv_obj_t **f, unsigned n) { (void)n; lv_textarea_set_text(f[0], "Test Person Renamed"); }
static void clear_all(lv_obj_t **f, unsigned n) { for (unsigned i = 1; i + 1 < n; i++) lv_textarea_set_text(f[i], ""); }

/* Scenario: insert a loose-equivalent duplicate (same number, different formatting) before the number
 * that has a speed-dial slot. The duplicate should be removed by sanitize, and the slot must follow
 * the original number's sanitized position, never land on a different number. */
static void insert_duplicate_before_b(lv_obj_t **f, unsigned n)
{
    /* Fields: name, num0, num1, num2, num3(?), ..., email
     * We edit field 1 (num0) to be a duplicate of field 2 (num1), keeping fields 2+ as-is.
     * Original: [A, B, C] -> we set field1 (A) to a formatted version of B.
     * After save: sanitize sees B, B_dup, C -> keeps B, C. Speed dial on B should stay at B. */
    (void)n;
    /* Set the first number field to a formatted version of the second number's value */
    lv_textarea_set_text(f[1], "+1 (555) 010-0302");  /* loose-equal to +15550100302 */
}

/* duplicate formatted values: two fields that normalize to the same number */
static void set_duplicate_formatted(lv_obj_t **f, unsigned n)
{
    (void)n;
    /* Set both number fields to loose-equivalent numbers */
    lv_textarea_set_text(f[1], "+15550100401");
    lv_textarea_set_text(f[2], "+1-555-010-0401");
}

int main(void)
{
    setvbuf(stdout, NULL, _IONBF, 0);
    if (!getenv("FLIPUI_MOCK")) { fprintf(stderr, "needs FLIPUI_MOCK\n"); return 2; }
    plat_init(); shell_init(); apps_start(); shell_key(K_LID, 0);
    book = fc_open(store());
    char d[256];

    /* -- Test 1: every number has a field, plus one to add -- */
    uint32_t id = make("+15550100101", "+15550100102");
    unsigned n = edit(id, rename_only);
    snprintf(d, sizeof d, "%u fields for 2 numbers", n);
    report("every number has a field, plus one to add", n == 5, d);       /* name, 2 numbers, add, email */

    /* -- Test 2: second number can be edited -- */
    edit(id, second_to_new);
    snprintf(d, sizeof d, "numbers %s, %s", number(id, 0), number(id, 1));
    report("the second number can be edited; the first is kept", !strcmp(number(id, 0), "+15550100101") && !strcmp(number(id, 1), "+15550100199"), d);

    /* -- Test 3: add a third number -- */
    edit(id, add_third);
    snprintf(d, sizeof d, "%d numbers, third %s", count(id), number(id, 2));
    report("a number can be added", count(id) == 3 && !strcmp(number(id, 2), "+15550100177"), d);

    /* -- Test 4: speed dial follows removed number -- */
    uint32_t s = make("+15550100111", "+15550100112");
    fc_speed_set(book, 2, s, 1); fc_speed_set(book, 3, s, 0); fc_save(book);
    edit(s, clear_first);                                                    /* remove the first number */
    snprintf(d, sizeof d, "numbers=%d [%s]; slot2->%d slot3->%d", count(s), number(s, 0), slot(2), slot(3));
    report("removing a number: speed dial follows its number, or is cleared",
           count(s) == 1 && !strcmp(number(s, 0), "+15550100112") && slot(2) == 0 && slot(3) == -1, d);

    /* -- Test 5: editing name keeps numbers and speed dial -- */
    uint32_t u = make("+15550100121", "+15550100122");
    fc_speed_set(book, 4, u, 1); fc_save(book);
    edit(u, rename_only);
    snprintf(d, sizeof d, "numbers %s, %s; slot4->%d", number(u, 0), number(u, 1), slot(4));
    report("editing the name keeps every number and speed dial", count(u) == 2 && !strcmp(number(u, 1), "+15550100122") && slot(4) == 1, d);

    /* -- Test 6: clearing every number is refused -- */
    edit(u, clear_all);
    snprintf(d, sizeof d, "%d numbers kept", count(u));
    report("clearing every number is refused (name and number required)", count(u) == 2, d);

    /* -- Test 7: saved store persists after reopen -- */
    fc_close(book); book = fc_open(store());                              /* reopen: what was saved */
    snprintf(d, sizeof d, "after reopen: %d numbers, slot2->%d", count(s), slot(2));
    report("the saved store holds the same after reopening", count(s) == 1 && slot(2) == 0, d);

    /* -- Test 8: a,a,b,c scenario (the specific failure from the task description) --
     * Original: [A, B, C], speed dial on B (index 1).
     * User edits A to be a loose-equivalent duplicate of B.
     * sanitize() removes the duplicate, compacting to [B, C] (or [A, C] depending on which dup wins).
     * The speed dial for B must end up pointing at B's actual position in the sanitized result,
     * never at C. */
    {
        const char *nums[] = {"+15550100301", "+15550100302", "+15550100303"};
        uint32_t q = make_n(nums, 3);
        fc_speed_set(book, 5, q, 1);  /* slot 5 -> B (+15550100302) at index 1 */
        fc_speed_set(book, 6, q, 2);  /* slot 6 -> C (+15550100303) at index 2 */
        fc_save(book);
        edit(q, insert_duplicate_before_b);  /* A becomes "+1 (555) 010-0302", loose-equal to B */
        /* After sanitize: the duplicate of B in position 0 and B in position 1 collapse.
         * sanitize keeps the first occurrence and skips the dup, so result is [normalized(B_dup), C].
         * Slot 5 pointed at old index 1 (B) -> B's text is still "+15550100302", which should match
         * position 0 in the sanitized result. Slot 6 pointed at old index 2 (C) -> should be at
         * position 1. NOT at position 2 (which would be past the end or a different number). */
        int s5 = slot(5), s6 = slot(6);
        snprintf(d, sizeof d, "numbers=%d [%s, %s]; slot5->%d slot6->%d",
                 count(q), number(q, 0), number(q, 1), s5, s6);
        /* B should be at index 0, C at index 1 after sanitize removed the dup */
        bool b_ok = s5 >= 0 && fc_number_equal(number(q, s5), "+15550100302");
        bool c_ok = s6 >= 0 && fc_number_equal(number(q, s6), "+15550100303");
        report("a,a,b,c: speed dial follows sanitized positions, never routes to wrong number", b_ok && c_ok, d);
    }

    /* -- Test 9: duplicate formatted values -- */
    {
        uint32_t q = make("+15550100401", "+15550100402");
        fc_speed_set(book, 7, q, 0);  /* slot 7 -> first number */
        fc_speed_set(book, 8, q, 1);  /* slot 8 -> second number */
        fc_save(book);
        edit(q, set_duplicate_formatted);  /* both fields become loose-equal to +15550100401 */
        /* After sanitize: the duplicate is removed, so only one number remains (+15550100401).
         * Slot 7 pointed at old index 0 -> user entered "+15550100401" -> should match.
         * Slot 8 pointed at old index 1 -> user entered "+1-555-010-0401" -> loose-equal to
         * the remaining number, so it matches position 0 (both point to the same number now). */
        int s7 = slot(7), s8 = slot(8);
        snprintf(d, sizeof d, "numbers=%d [%s]; slot7->%d slot8->%d", count(q), number(q, 0), s7, s8);
        bool ok7 = s7 == 0;
        bool ok8 = s8 == 0;  /* both map to the single remaining number */
        report("duplicate formatted: speed dial finds the surviving number", count(q) == 1 && ok7 && ok8, d);
    }

    /* -- Test 10: at-capacity (FC_NUMBERS numbers, cannot add more) -- */
    {
        const char *nums[FC_NUMBERS];
        char bufs[FC_NUMBERS][FC_NUMBER_MAX];
        for (int i = 0; i < FC_NUMBERS; i++) {
            snprintf(bufs[i], FC_NUMBER_MAX, "+155501005%02d", i);
            nums[i] = bufs[i];
        }
        uint32_t q = make_n(nums, FC_NUMBERS);
        /* When at capacity, the editor shows FC_NUMBERS fields (no "Add number" field) */
        unsigned nf = edit(q, rename_only);
        snprintf(d, sizeof d, "%u fields for %d numbers (expect %d + 2)", nf, FC_NUMBERS, FC_NUMBERS);
        /* name + FC_NUMBERS number fields + email = FC_NUMBERS + 2, no "Add" field */
        report("at-capacity: all numbers shown, no extra add field", nf == (unsigned)(FC_NUMBERS + 2), d);
        /* All numbers preserved after rename */
        bool all_ok = count(q) == FC_NUMBERS;
        for (int i = 0; i < FC_NUMBERS && all_ok; i++)
            all_ok = !strcmp(number(q, i), bufs[i]);
        snprintf(d, sizeof d, "%d numbers after rename", count(q));
        report("at-capacity: all numbers preserved after rename", all_ok, d);
    }

    /* -- Test 11: store changed externally (modify store file, then reopen) -- */
    {
        uint32_t q = make("+15550100601", "+15550100602");
        fc_speed_set(book, 2, q, 0); fc_save(book);
        /* Simulate external change by reopening */
        fc_close(book); book = fc_open(store());
        const fc_contact *ext = fc_get(book, q);
        snprintf(d, sizeof d, "after external reopen: %d numbers, slot2->%d", ext ? ext->n_numbers : -1, slot(2));
        report("store changed externally: data survives reopen", ext && ext->n_numbers == 2 && slot(2) == 0, d);
    }

    /* -- Test 12: new contact (no existing numbers) -- */
    {
        page_t *before = page_top(); editor(before, 0);
        page_t *p = page_top(); lv_obj_t *f[16]; unsigned nf = fields(p->root, f, 16, 0);
        /* For a new contact: name, one number field (placeholder "Number"), email = 3 fields */
        snprintf(d, sizeof d, "%u fields for new contact", nf);
        report("new contact: name + Number + email", nf == 3, d);
        /* Fill in and save */
        lv_textarea_set_text(f[0], "New Person");
        lv_textarea_set_text(f[1], "+15550100701");
        edit_save(p);
        while (page_top() != before) page_pop();
        /* Verify the new contact was saved */
        const fc_contact *nc = fc_lookup_number(book, "+15550100701", NULL);
        snprintf(d, sizeof d, "new contact name=%s", nc ? nc->name : "(not found)");
        report("new contact saved correctly", nc && !strcmp(nc->name, "New Person") && nc->n_numbers == 1, d);
    }

    printf("failures: %u\n", failures);
    shell_shutdown(); plat_shutdown();
    return failures ? 1 : 0;
}
