/* Two parts of vvmd that would bring a library each, replaced by the little this phone needs of them:
 * phone-utils.cpp (libphonenumber): the interface matches numbers to contacts by its own tables, so a caller's number is
 * kept as the carrier gave it, without its punctuation. resolve.c (c-ares, for name servers of a modem's own link): the
 * system resolves names. GPL-2.0-or-later, as vvmd. */
#include <string.h>
#include "phone-utils.h"
#include "resolve.h"

gboolean
phone_utils_simple_is_valid (const char *number)
{
  return number && *number && strspn (number, "+()-. 0123456789") == strlen (number);
}

gboolean
phone_utils_is_valid (const char *number, const char *country_code)
{
  return phone_utils_simple_is_valid (number);
}

gchar *
phone_utils_format_number_e164 (const char *number, const char *country_code, gboolean return_original_number)
{
  GString *plain;

  if (!phone_utils_simple_is_valid (number))
    return return_original_number ? g_strdup (number) : NULL;
  plain = g_string_new (NULL);
  for (; *number; number++)
    if (g_ascii_isdigit (*number) || (*number == '+' && !plain->len))
      g_string_append_c (plain, *number);
  return g_string_free (plain, FALSE);
}

char *
vvm_resolve_resolve_host (const char *host, const char *interface, const char *ipv4_csv, const char *ipv6_csv)
{
  return NULL;          /* the callers then leave the name to curl */
}

int
vvm_resolve_ip_version (const char *src)
{
  return -1;
}
