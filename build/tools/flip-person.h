/* The person's data belongs to the GUI's user, flip-ui (docs/platform/privileges.md, step 3 (c2)). Its id is the
 * one of /usr/share/flip/our-ids (tests/test_person_data.py holds the two equal); C writers that run as root give
 * what they create in the person's stores to it, as /usr/local/lib/flip/person.py does for the Python ones. */
#ifndef FLIP_PERSON_H
#define FLIP_PERSON_H
#define FLIP_PERSON_UID 10100
#define FLIP_PERSON_GID 10100
/* the media parser's own user (our-ids flip-parse): flip-hookd runs flip-ffmpeg as it, no groups */
#define FLIP_PARSE_UID 10101
#endif
