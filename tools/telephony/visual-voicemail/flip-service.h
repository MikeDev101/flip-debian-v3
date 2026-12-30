/* What flip.c (the plugin) uses of the mailbox side (flip-service.c, part of vvmd's service.c). GPL-2.0-or-later. */
#pragma once
#include <glib.h>

struct vvm_service;
enum flip_state { FLIP_WAITING, FLIP_READY, FLIP_OFFLINE, FLIP_REFUSED, FLIP_UNAVAILABLE };

void flip_service_state (struct vvm_service *service, enum flip_state state);
enum flip_state flip_service_known (struct vvm_service *service);
void flip_service_announced (struct vvm_service *service, gboolean announced);
void flip_service_list (struct vvm_service *service);
int flip_sound_seconds (const unsigned char *data, gsize length);
void flip_changed (void);       /* the plugin's: a voicemail was deleted or heard here; the mailbox is to be told */
