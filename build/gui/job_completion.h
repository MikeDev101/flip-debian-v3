#ifndef FLIP_JOB_COMPLETION_H
#define FLIP_JOB_COMPLETION_H
#include <stdbool.h>
/* True only during a callback whose operation was proved not dispatched; outside/unknown is false. */
bool job_completion_not_dispatched(void);
#endif
