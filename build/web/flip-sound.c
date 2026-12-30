/* Firefox's sound card: an ALSA output that hands what is played to flip-web ($FLIP_WEB_SOUND, a local socket), 48 kHz
 * stereo S16. flip-web mixes the streams and plays them through flip-audiod on the interface's word; the browser's user
 * has neither the sound card nor the audio service. build/web/asound.conf makes it the default. docs/ui/browser.md */
#include <alsa/asoundlib.h>
#include <alsa/pcm_external.h>
#include <pthread.h>
#include <signal.h>
#include <stdbool.h>
#include <stdlib.h>
#include <sys/eventfd.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

#define FRAME 4
#define PIECE 480               /* 10 ms */
#define QUEUED 8192             /* bytes under way to flip-web; the kernel counts its own overhead in */
#define LATER 7200              /* 150 ms: from here to the loudspeaker (flip-web's queue, flip-audiod's and the card's) */

/* Firefox insists that as much is taken as is said to fit, so what it writes lies in a buffer of the promised size, and a
 * thread brings it to flip-web, whose reading sets the pace. io.poll_fd, an eventfd, is readable while a period fits. */
struct card {
	snd_pcm_ioplug_t io;
	pthread_t thread; pthread_mutex_t lock; pthread_cond_t change;
	int to; bool ends, gone;
	char *buffer; snd_pcm_uframes_t size, period, at, held;         /* held: frames waiting, the first at AT */
};
static struct card *card_of(snd_pcm_ioplug_t *io) { return io->private_data; }
static void fits(struct card *c)                                        /* with the lock */
{
	eventfd_t n;
	if (c->gone || c->size - c->held >= c->period) eventfd_write(c->io.poll_fd, 1); else eventfd_read(c->io.poll_fd, &n);
}
static void *bring(void *data)
{
	struct card *c = data; char piece[PIECE * FRAME];
	pthread_mutex_lock(&c->lock);
	while (!c->ends) {
		if (!c->held || c->gone) { pthread_cond_wait(&c->change, &c->lock); continue; }
		snd_pcm_uframes_t n = c->held < PIECE ? c->held : PIECE;
		if (n > c->size - c->at) n = c->size - c->at;
		memcpy(piece, c->buffer + c->at * FRAME, n * FRAME);
		c->at = (c->at + n) % c->size; c->held -= n;
		fits(c); pthread_cond_broadcast(&c->change);
		pthread_mutex_unlock(&c->lock);
		bool lost = false;
		for (size_t done = 0; done < n * FRAME && !lost;) {
			ssize_t went = send(c->to, piece + done, n * FRAME - done, MSG_NOSIGNAL);
			if (went > 0) done += (size_t)went; else lost = errno != EINTR;
		}
		pthread_mutex_lock(&c->lock);
		if (lost) { c->gone = true; fits(c); pthread_cond_broadcast(&c->change); }
	}
	pthread_mutex_unlock(&c->lock);
	return NULL;
}
static void drop(struct card *c) { pthread_mutex_lock(&c->lock); c->held = 0; fits(c); pthread_mutex_unlock(&c->lock); }
static int card_start(snd_pcm_ioplug_t *io) { (void)io; return 0; }
static int card_stop(snd_pcm_ioplug_t *io) { drop(card_of(io)); return 0; }
static int card_drain(snd_pcm_ioplug_t *io)
{
	struct card *c = card_of(io);
	pthread_mutex_lock(&c->lock);
	while (c->held && !c->gone) pthread_cond_wait(&c->change, &c->lock);
	pthread_mutex_unlock(&c->lock);
	return 0;
}
static int card_params(snd_pcm_ioplug_t *io, snd_pcm_hw_params_t *params)
{
	(void)params; struct card *c = card_of(io); char *room = malloc(io->buffer_size * FRAME);
	if (!room) return -ENOMEM;
	pthread_mutex_lock(&c->lock);
	free(c->buffer); c->buffer = room; c->size = io->buffer_size; c->period = io->period_size; c->at = c->held = 0; fits(c);
	pthread_mutex_unlock(&c->lock);
	return 0;
}
static int card_prepare(snd_pcm_ioplug_t *io) { drop(card_of(io)); return 0; }
static snd_pcm_sframes_t card_pointer(snd_pcm_ioplug_t *io)
{
	struct card *c = card_of(io);
	pthread_mutex_lock(&c->lock);
	snd_pcm_sframes_t held = c->gone ? -1 : (snd_pcm_sframes_t)c->held;
	pthread_mutex_unlock(&c->lock);
	return held < 0 ? -ENODEV : (snd_pcm_sframes_t)((io->appl_ptr + io->buffer_size - (snd_pcm_uframes_t)held) % io->buffer_size);
}
static int card_delay(snd_pcm_ioplug_t *io, snd_pcm_sframes_t *delay)
{
	struct card *c = card_of(io);
	pthread_mutex_lock(&c->lock); *delay = (snd_pcm_sframes_t)c->held + LATER; pthread_mutex_unlock(&c->lock);
	return 0;
}
static snd_pcm_sframes_t card_transfer(snd_pcm_ioplug_t *io, const snd_pcm_channel_area_t *areas, snd_pcm_uframes_t offset, snd_pcm_uframes_t size)
{
	struct card *c = card_of(io); const char *from = (const char *)areas->addr + (areas->first + areas->step * offset) / 8;
	pthread_mutex_lock(&c->lock);
	if (size > c->size - c->held) size = c->size - c->held;
	for (snd_pcm_uframes_t done = 0; done < size;) {
		snd_pcm_uframes_t to = (c->at + c->held) % c->size, n = size - done < c->size - to ? size - done : c->size - to;
		memcpy(c->buffer + to * FRAME, from + done * FRAME, n * FRAME);
		c->held += n; done += n;
	}
	fits(c); pthread_cond_broadcast(&c->change);
	pthread_mutex_unlock(&c->lock);
	return size ? (snd_pcm_sframes_t)size : -EAGAIN;
}
static int card_revents(snd_pcm_ioplug_t *io, struct pollfd *polled, unsigned count, unsigned short *revents)
{
	(void)io; *revents = count && polled->revents & POLLIN ? POLLOUT : 0;
	return 0;
}
static void card_free(struct card *c)
{
	if (c->to >= 0) close(c->to);
	if (c->io.poll_fd >= 0) close(c->io.poll_fd);
	free(c->buffer); free(c);
}
static int card_close(snd_pcm_ioplug_t *io)
{
	struct card *c = card_of(io);
	pthread_mutex_lock(&c->lock); c->ends = true; pthread_cond_broadcast(&c->change); pthread_mutex_unlock(&c->lock);
	shutdown(c->to, SHUT_RDWR);                             /* it may be waiting to send */
	pthread_join(c->thread, NULL);
	card_free(c);
	return 0;
}
static const snd_pcm_ioplug_callback_t calls = {.start = card_start, .stop = card_stop, .drain = card_drain, .hw_params = card_params, .prepare = card_prepare,
	.pointer = card_pointer, .delay = card_delay, .transfer = card_transfer, .poll_revents = card_revents, .close = card_close};

static int joined(void)
{
	const char *path = getenv("FLIP_WEB_SOUND");
	struct sockaddr_un at = {.sun_family = AF_UNIX};
	if (!path || strlen(path) >= sizeof at.sun_path) return -1;
	strcpy(at.sun_path, path);
	int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0), room = QUEUED;
	if (fd >= 0 && !setsockopt(fd, SOL_SOCKET, SO_SNDBUF, &room, sizeof room) && !connect(fd, (struct sockaddr *)&at, sizeof at)) return fd;
	if (fd >= 0) close(fd);
	return -1;
}
SND_PCM_PLUGIN_DEFINE_FUNC(flipweb)
{
	(void)root; (void)conf;
	static const unsigned access[] = {SND_PCM_ACCESS_RW_INTERLEAVED, SND_PCM_ACCESS_MMAP_INTERLEAVED}, format[] = {SND_PCM_FORMAT_S16_LE};
	if (stream != SND_PCM_STREAM_PLAYBACK) return -ENODEV;
	struct card *card = calloc(1, sizeof *card);
	if (!card) return -ENOMEM;
	pthread_mutex_init(&card->lock, NULL); pthread_cond_init(&card->change, NULL);
	card->to = joined();
	card->io = (snd_pcm_ioplug_t){.version = SND_PCM_IOPLUG_VERSION, .name = "The phone", .callback = &calls, .private_data = card,
		.poll_fd = eventfd(0, EFD_CLOEXEC | EFD_NONBLOCK), .poll_events = POLLIN};
	sigset_t all, before; sigfillset(&all); pthread_sigmask(SIG_SETMASK, &all, &before);
	bool began = card->to >= 0 && card->io.poll_fd >= 0 && !pthread_create(&card->thread, NULL, bring, card);
	pthread_sigmask(SIG_SETMASK, &before, NULL);
	if (!began) { card_free(card); return -ENODEV; }
	int bad = snd_pcm_ioplug_create(&card->io, name, stream, mode);
	if (bad < 0) { card_close(&card->io); return bad; }
	if ((bad = snd_pcm_ioplug_set_param_list(&card->io, SND_PCM_IOPLUG_HW_ACCESS, 2, access)) < 0 ||
	    (bad = snd_pcm_ioplug_set_param_list(&card->io, SND_PCM_IOPLUG_HW_FORMAT, 1, format)) < 0 ||
	    (bad = snd_pcm_ioplug_set_param_minmax(&card->io, SND_PCM_IOPLUG_HW_CHANNELS, 2, 2)) < 0 ||
	    (bad = snd_pcm_ioplug_set_param_minmax(&card->io, SND_PCM_IOPLUG_HW_RATE, 48000, 48000)) < 0 ||
	    (bad = snd_pcm_ioplug_set_param_minmax(&card->io, SND_PCM_IOPLUG_HW_PERIOD_BYTES, 256, 65536)) < 0 ||
	    (bad = snd_pcm_ioplug_set_param_minmax(&card->io, SND_PCM_IOPLUG_HW_BUFFER_BYTES, 1024, 262144)) < 0 ||
	    (bad = snd_pcm_ioplug_set_param_minmax(&card->io, SND_PCM_IOPLUG_HW_PERIODS, 2, 1024)) < 0) {
		snd_pcm_ioplug_delete(&card->io);           /* closes it: card_close */
		return bad;
	}
	*pcmp = card->io.pcm;
	return 0;
}
SND_PCM_PLUGIN_SYMBOL(flipweb)
