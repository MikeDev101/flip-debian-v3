#define _GNU_SOURCE
#include "links.h"
#include <ctype.h>
#include <stdio.h>
#include <string.h>
#include <strings.h>

static bool space(char c) { return !c || strchr(" \t\r\n\v\f", c); }
static bool letter(char c) { return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z'); }
static bool digit(char c) { return c >= '0' && c <= '9'; }

/* The signs at a word's two ends. A mark of more than one byte ("“") is not cut: a word that has one keeps it. */
static bool before_word(char c) { return c && strchr("([{<\"'*_~", c); }
static bool after_word(char c) { return c && strchr(")]}>\"'*_~.,;:!?", c); }

static size_t scheme(const char *at)
{
    return !strncasecmp(at, "https://", 8) ? 8 : !strncasecmp(at, "http://", 7) ? 7 : 0;
}
/* The end of the run at START, without the signs that belong to the sentence. ")" stays while the run opened it. */
static size_t run_end(const char *text, size_t start)
{
    size_t end = start; int open = 0;
    while (!space(text[end])) { open += (text[end] == '(') - (text[end] == ')'); end++; }
    while (end > start + 1 && after_word(text[end - 1]) && !(text[end - 1] == ')' && open >= 0)) { open += text[end - 1] == ')'; end--; }
    return end;
}
/* The name of a host: how much of AT it is, and whether it ends as one on the internet does. */
static bool host(const char *at, size_t length)
{
    static const char *const known[] = {"com", "org", "net", "edu", "gov", "mil", "int", "info", "biz", "io", "co", "app", "dev", "tv", "fm",
        "us", "uk", "ca", "au", "de", "fr", "es", "it", "nl", "eu", "ch", "jp", "in", "br", "mx", "online", "shop", "site", "news", NULL};
    size_t n = 0, last = 0; bool dot = false;
    for (; n < length && (letter(at[n]) || digit(at[n]) || at[n] == '-' || at[n] == '.'); n++) {
        if (at[n] != '.') continue;
        if (n == last) return false;                          /* ".." or a dot first */
        last = n + 1; dot = true;
    }
    size_t end = n - last;
    if (!dot || end < 2) return false;
    for (size_t i = last; i < n; i++) if (!letter(at[i])) return false;
    if (n < length && !strchr("/:?#", at[n])) return false;
    if (n + 1 < length && at[n] == '/') return true;                     /* "bit.ly/3x": a path says it is one */
    for (const char *const *k = known; *k; k++) if (strlen(*k) == end && !strncasecmp(at + last, *k, end)) return true;
    return false;
}
static bool is_link(const char *text, struct span s)
{
    const char *at = text + s.start; size_t length = s.end - s.start, skip = scheme(at);
    if (skip) return length > skip && (letter(at[skip]) || digit(at[skip]) || at[skip] == '[' || (at[skip] & 0x80));
    if (memchr(at, '@', length)) return false;
    if (length > 4 && !strncasecmp(at, "www.", 4)) return memchr(at + 4, '.', length - 4) != NULL;
    return host(at, length);
}

bool text_word(const char *text, size_t from, struct span *word)
{
    while (text[from] && space(text[from])) from++;
    if (!text[from]) return false;
    size_t start = from;
    while (before_word(text[start])) start++;
    if (start > from && !space(text[start])) { *word = (struct span){from, start}; return true; }
    /* inside a run whose words before are taken: only the signs after it are left */
    size_t end = run_end(text, from);
    if (after_word(text[from]) && end == from + 1) { while (!space(text[end])) end++; }
    *word = (struct span){from, end};
    return true;
}
bool text_link(const char *text, size_t from, struct span *link)
{
    while (text_word(text, from, link)) {
        if (is_link(text, *link)) return true;
        from = link->end;
        /* "at:https://…", "see(https://…": an address inside a run */
        for (size_t i = link->start + 1; i < link->end; i++)
            if (scheme(text + i)) {
                *link = (struct span){i, run_end(text, i)};
                if (is_link(text, *link)) return true;
            }
    }
    return false;
}
bool link_address(char *out, size_t size, const char *text, struct span link)
{
    int length = (int)(link.end - link.start);
    return snprintf(out, size, "%s%.*s", scheme(text + link.start) ? "" : "https://", length, text + link.start) < (int)size;
}

static bool ends(const char *name, const char *with)
{
    size_t n = strlen(name), w = strlen(with);
    return n >= w && !strcasecmp(name + n - w, with);
}
/* An address up to one of STOP, the few names of characters that an address can hold put back. */
static bool taken(char *out, size_t size, const char *from, const char *stop)
{
    static const struct { const char *name; char is; } names[] = {{"&amp;", '&'}, {"&#38;", '&'}, {"&#39;", '\''}, {"&#x27;", '\''}, {"&quot;", '"'}};
    size_t n = 0;
    if (!scheme(from)) return false;
    while (*from && !strchr(stop, *from)) {
        char c = *from; size_t used = 1;
        for (unsigned i = 0; c == '&' && i < sizeof names / sizeof *names; i++)
            if (!strncasecmp(from, names[i].name, strlen(names[i].name))) { c = names[i].is; used = strlen(names[i].name); break; }
        if (n + 1 >= size || (unsigned char)c <= ' ') return false;
        out[n++] = c; from += used;
    }
    out[n] = 0;
    return is_link(out, (struct span){0, n});
}
/* Letters outside the tags: a page that says more than its link is a page to read. */
static size_t said_outside(const char *html)
{
    size_t n = 0; bool tag = false, link = false;
    for (; *html; html++) {
        if (*html == '<') { tag = true; if (!strncasecmp(html, "<a", 2) && space(html[2])) link = true; if (!strncasecmp(html, "</a", 3)) link = false; }
        else if (*html == '>') tag = false;
        else if (!tag && !link && !space(*html)) n++;
    }
    return n;
}
bool link_file(char *out, size_t size, const char *name, const char *head)
{
    if (ends(name, ".url")) {
        const char *at = strcasestr(head, "\nURL=");
        return at && taken(out, size, at + 5, "\r\n");
    }
    if (ends(name, ".webloc")) {
        const char *at = strcasestr(head, "<string>");
        return at && taken(out, size, at + 8, "<");
    }
    if (!ends(name, ".html") && !ends(name, ".htm")) return false;
    if (strcasestr(head, "<script") || strcasestr(head, "<img") || strcasestr(head, "<form") || said_outside(head) > 200) return false;
    unsigned found = 0; char other[2048];
    for (const char *at = head; (at = strcasestr(at, "href=")); ) {
        at += 5;
        char quote[] = {*at == '"' || *at == '\'' ? *at++ : '>', 0};
        if (!taken(found ? other : out, found ? sizeof other : size, at, quote[0] == '>' ? "> " : quote)) return false;
        if (found++ && strcmp(other, out)) return false;
    }
    return found > 0;
}
