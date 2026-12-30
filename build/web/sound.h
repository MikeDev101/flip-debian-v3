#ifndef FLIP_WEB_SOUND_H
#define FLIP_WEB_SOUND_H
/* What Firefox plays, mixed and written to flip-audiod's stream, which flip-ui opens and hands over (sound.c). */
enum sound_said { SOUND_OVER, SOUND_BEGINS, SOUND_WAITS };      /* quiet; sound after quiet, or still with no speaker: asks for one */
int sound_listen(const char *path, void (*tell)(enum sound_said));       /* 0, or -1 */
void sound_speaker(int fd);             /* a stream just asked for: 48 kHz stereo S16; -1: the one it has is given back */
#endif
