/* cc -Wall -Wextra -Werror -o t test_links.c links.c && ./t */
#include "links.h"
#include <stdio.h>
#include <string.h>

static int bad;
static void is(const char *what, const char *got, const char *want)
{ if (strcmp(got, want)) { bad++; printf("%s: \"%s\", not \"%s\"\n", what, got, want); } }
static void links(const char *text, const char *want)
{
    char all[1000] = "", one[500]; struct span s; size_t from = 0;
    while (text_link(text, from, &s)) { link_address(one, sizeof one, text, s); strcat(strcat(all, all[0] ? "|" : ""), one); from = s.end; }
    is(text, all, want);
}
static void words(const char *text, const char *want)
{
    char all[1000] = ""; struct span s; size_t from = 0;
    while (text_word(text, from, &s)) { if (all[0]) strcat(all, "|"); strncat(all, text + s.start, s.end - s.start); from = s.end; }
    is(text, all, want);
}
static void file(const char *name, const char *head, const char *want)
{ char out[500]; is(head, link_file(out, sizeof out, name, head) ? out : "", want); }

int main(void)
{
    words("", ""); words("  \n ", ""); words("one two", "one|two"); words("Call (555-0100).", "Call|(|555-0100|).");
    words("wait... what?!", "wait|...|what|?!"); words("- . -", "-|.|-"); words("\"Yes,\" he said", "\"|Yes|,\"|he|said");
    words("code: 483920.", "code|:|483920|."); words("((", "(("); words(")", ")"); words("a)", "a|)"); words("f(x) ok", "f(x)|ok");
    words("caf\xc3\xa9, th\xc3\xa9", "caf\xc3\xa9|,|th\xc3\xa9"); words("...", "...");

    links("nothing here", ""); links("", "");
    links("See https://example.com/a?b=c&d=e.", "https://example.com/a?b=c&d=e");
    links("(https://example.com/a_(b)) and http://x.example:8000/live", "https://example.com/a_(b)|http://x.example:8000/live");
    links("www.example.com, example.org!", "https://www.example.com|https://example.org");
    links("bit.ly/3xYz track.ly", "https://bit.ly/3xYz");
    links("mail me@example.com or a.b@example.co.uk", "");
    links("1.5 and 3.14/2 e.g. a.m./p.m. end.Next 10.0.0.1 file.txt", "");
    links("one\nhttps://a.example/\nHTTPS://B.example/x", "https://a.example/|HTTPS://B.example/x");
    links("link:https://a.example/z", "https://a.example/z"); links("https:// http://", "");
    links("Example.COM/path?x=1#y", "https://Example.COM/path?x=1#y"); links("..com .com a..com", "");

    file("bluetooth_content_share.html", "<html><head><meta http-equiv=\"Content-Type\" content=\"text/html; charset=UTF-8\"/></head><body>"
         "<a href=\"https://example.com/a?b=1&amp;c=2\">https://example.com/a?b=1&amp;c=2</a></body></html>", "https://example.com/a?b=1&c=2");
    file("share.HTM", "<a href='http://radio.example:8000/live'>Listen</a><a href='http://radio.example:8000/live'>x</a>", "http://radio.example:8000/live");
    file("two.html", "<a href=\"https://a.example/\">a</a><a href=\"https://b.example/\">b</a>", "");
    file("page.html", "<script>1</script><a href=\"https://a.example/\">a</a>", "");
    file("local.html", "<a href=\"next.html\">next</a>", ""); file("bad.html", "<a href=\"https://a.example/", "https://a.example/");
    file("none.html", "<p>hello</p>", ""); file("js.html", "<a href=\"javascript:alert(1)\">x</a>", "");
    char said[600] = "<a href=\"https://a.example/\">a</a>"; memset(said + strlen(said), 'w', 300); file("long.html", said, "");
    file("x.url", "[InternetShortcut]\r\nURL=https://a.example/z\r\nIconIndex=0\r\n", "https://a.example/z"); file("x.url", "[InternetShortcut]\r\n", "");
    file("x.webloc", "<plist><dict><key>URL</key><string>https://a.example/?a=1&amp;b=2</string></dict></plist>", "https://a.example/?a=1&b=2");
    file("x.webloc", "bplist00", ""); file("notes.txt", "https://a.example/", "");
    char small[8]; struct span s; if (!text_link("https://a.example", 0, &s) || link_address(small, sizeof small, "https://a.example", s)) { bad++; puts("size"); }
    printf(bad ? "%d failed\n" : "links: ok\n", bad);
    return bad != 0;
}
