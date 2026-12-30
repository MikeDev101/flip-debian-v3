// Off-screen OpenGL ES check for the Vortex V3's graphics chip: draws phone-like 240x320 frames with the chip and with the
// processor, compares every pixel and prints both times.   gl-menu [frames]   Nothing reaches the display.
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES2/gl2.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <sys/resource.h>

enum { W = 240, H = 320, T = 256, PAGE = 1024, MAXQ = 400 };
static uint32_t atlas[T * T], page[PAGE * PAGE], cpu[W * H], gpu[W * H];
struct quad { int x, y, w, h, u, v; };
static struct quad q[MAXQ];
static int nq;

static double now(clockid_t c) { struct timespec t; clock_gettime(c, &t); return t.tv_sec * 1e3 + t.tv_nsec / 1e6; }
static void die(const char *s) { printf("FAIL %s (egl %x, gl %x)\n", s, eglGetError(), glGetError()); exit(1); }

static GLuint shader(GLenum type, const char *src)
{
	GLuint s = glCreateShader(type); GLint ok; char log[500];
	glShaderSource(s, 1, &src, NULL); glCompileShader(s); glGetShaderiv(s, GL_COMPILE_STATUS, &ok);
	if (!ok) { glGetShaderInfoLog(s, sizeof log, NULL, log); puts(log); die("shader"); }
	return s;
}
static GLuint program(const char *fs)
{
	GLuint p = glCreateProgram(); GLint ok;
	glAttachShader(p, shader(GL_VERTEX_SHADER, "attribute vec2 p; attribute vec2 t; varying vec2 c; void main(){"
		"c=t; gl_Position=vec4(p.x/120.0-1.0, p.y/160.0-1.0, 0.0, 1.0);}"));
	glAttachShader(p, shader(GL_FRAGMENT_SHADER, fs));
	glBindAttribLocation(p, 0, "p"); glBindAttribLocation(p, 1, "t");
	glLinkProgram(p); glGetProgramiv(p, GL_LINK_STATUS, &ok);
	if (!ok) die("link");
	return p;
}
static GLuint texture(int w, int h, const void *px, GLenum filter)
{
	GLuint t; glGenTextures(1, &t); glBindTexture(GL_TEXTURE_2D, t);
	glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, w, h, 0, GL_RGBA, GL_UNSIGNED_BYTE, px);
	glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, filter); glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, filter);
	glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE); glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
	return t;
}

/* one pixel over another, straight alpha */
static uint32_t over(uint32_t d, uint32_t s)
{
	uint32_t a = s >> 24, r = 0;
	for (int k = 0; k < 24; k += 8) r |= (((s >> k & 255) * a + (d >> k & 255) * (255 - a) + 127) / 255) << k;
	return r | 0xff000000;
}
static void menu_layout(int f)
{
	nq = 0;
	for (int i = 0; i < 12; i++) q[nq++] = (struct quad){ 12 + i % 3 * 76, 30 + i / 3 * 70 + f % 5, 64, 48, i % 4 * 64, i / 4 * 48 };
	for (int i = 0; i < 180; i++) q[nq++] = (struct quad){ 4 + i % 30 * 7, 4 + i / 30 * 50 + f % 5, 8, 12, i % 32 * 8, 160 + i / 32 * 12 };
}
static void quads_cpu(const uint32_t *tex, int stride)
{
	for (int i = 0; i < nq; i++)
		for (int y = 0; y < q[i].h; y++)
			for (int x = 0; x < q[i].w; x++) {
				uint32_t *d = &cpu[(q[i].y + y) * W + q[i].x + x];
				*d = over(*d, tex[(q[i].v + y) * stride + q[i].u + x]);
			}
}
static void quads_gpu(float size)
{
	static float v[MAXQ * 24]; int n = 0;
	for (int i = 0; i < nq; i++) for (int k = 0; k < 6; k++) {
		int r = k == 1 || k == 2 || k == 4, b = k == 2 || k == 4 || k == 5;
		if (k == 3) r = b = 0;
		v[n++] = q[i].x + r * q[i].w; v[n++] = q[i].y + b * q[i].h;
		v[n++] = (q[i].u + r * q[i].w) / size; v[n++] = (q[i].v + b * q[i].h) / size;
	}
	glVertexAttribPointer(0, 2, GL_FLOAT, 0, 16, v); glVertexAttribPointer(1, 2, GL_FLOAT, 0, 16, v + 2);
	glDrawArrays(GL_TRIANGLES, 0, nq * 6);
}
/* 5x5 average of the page: a stand-in for a page effect */
static void blur_cpu(int top)
{
	for (int y = 0; y < H; y++) for (int x = 0; x < W; x++) {
		unsigned s[3] = { 0 };
		for (int j = -2; j <= 2; j++) for (int i = -2; i <= 2; i++) {
			uint32_t p = page[(top + y + j) * PAGE + 100 + x + i];
			for (int k = 0; k < 3; k++) s[k] += p >> k * 8 & 255;
		}
		cpu[y * W + x] = 0xff000000 | (s[0] + 12) / 25 | (s[1] + 12) / 25 << 8 | (s[2] + 12) / 25 << 16;
	}
}

/* 64 rounds of plain arithmetic for each pixel, no memory: what a chip is best at */
static void math_cpu(void)
{
	for (int y = 0; y < H; y++) {
		float a[W], b[W];
		for (int x = 0; x < W; x++) { a[x] = (x + 0.5f) / 240; b[x] = (y + 0.5f) / 320; }
		for (int n = 0; n < 64; n++) for (int x = 0; x < W; x++) {
			float t = a[x] * a[x] * 0.5f + b[x] * 0.4f; b[x] = b[x] * b[x] * 0.3f + a[x] * 0.6f + 0.02f; a[x] = t + 0.05f;
		}
		for (int x = 0; x < W; x++) cpu[y * W + x] = 0xff000000 | (uint32_t)(a[x] * 255 + 0.5f) | (uint32_t)(b[x] * 255 + 0.5f) << 8;
	}
}
static GLuint copy, blur, math, ta, tp;
static void draw(int scene, int f, int top)
{
	glClearColor(0.2f, 0.2f, 0.2f, 1); glClear(GL_COLOR_BUFFER_BIT);
	glUseProgram(scene == 3 ? math : scene == 2 ? blur : copy);
	if (scene) { glDisable(GL_BLEND); nq = 1; q[0] = (struct quad){ 0, 0, W, H, 100, top }; glBindTexture(GL_TEXTURE_2D, tp); quads_gpu(PAGE); }
	else { glEnable(GL_BLEND); menu_layout(f + 5); glBindTexture(GL_TEXTURE_2D, ta); quads_gpu(T); }
}

int main(int argc, char **argv)
{
	int frames = argc > 1 ? atoi(argv[1]) : 200, bad = 0;
	for (int i = 0; i < T * T; i++) {
		int x = i % T, y = i / T;
		atlas[i] = y < 160 ? (uint32_t)(x * 5 % 256 | (y * 3 % 256) << 8 | 0x500000) | ((x ^ y) & 32 ? 0xffu : 0x80u) << 24
				   : 0xffffff | (uint32_t)((x * 37 + y * 91) % 256) << 24;
	}
	srand(1);
	for (int i = 0; i < PAGE * PAGE; i++) page[i] = 0xff000000 | (uint32_t)(rand() & 0xffffff);

	double t0 = now(CLOCK_MONOTONIC);
	EGLDisplay d = eglGetPlatformDisplay(EGL_PLATFORM_SURFACELESS_MESA, EGL_DEFAULT_DISPLAY, NULL);
	EGLConfig cfg; EGLint n = 0;
	if (!eglInitialize(d, NULL, NULL)) die("eglInitialize");
	eglBindAPI(EGL_OPENGL_ES_API);
	eglChooseConfig(d, (EGLint[]){ EGL_RENDERABLE_TYPE, EGL_OPENGL_ES2_BIT, EGL_SURFACE_TYPE, 0, EGL_NONE }, &cfg, 1, &n);
	EGLContext c = eglCreateContext(d, n ? cfg : EGL_NO_CONFIG_KHR, EGL_NO_CONTEXT, (EGLint[]){ EGL_CONTEXT_CLIENT_VERSION, 2, EGL_NONE });
	if (!c || !eglMakeCurrent(d, EGL_NO_SURFACE, EGL_NO_SURFACE, c)) die("context");
	printf("%s | %s\n", glGetString(GL_RENDERER), glGetString(GL_VERSION));
	GLint max; glGetIntegerv(GL_MAX_TEXTURE_SIZE, &max);
	printf("start %.0f ms, largest texture %d\n", now(CLOCK_MONOTONIC) - t0, max);

	GLuint fb, target = texture(W, H, NULL, GL_NEAREST);
	ta = texture(T, T, atlas, GL_NEAREST), tp = texture(PAGE, PAGE, page, GL_NEAREST);
	glGenFramebuffers(1, &fb); glBindFramebuffer(GL_FRAMEBUFFER, fb);
	glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, target, 0);
	if (glCheckFramebufferStatus(GL_FRAMEBUFFER) != GL_FRAMEBUFFER_COMPLETE) die("framebuffer");
	copy = program("precision highp float; varying vec2 c; uniform sampler2D s; void main(){gl_FragColor=texture2D(s,c);}");
	blur = program("precision highp float; varying vec2 c; uniform sampler2D s; void main(){vec3 a=vec3(0.0);"
		"for(int j=-2;j<=2;j++)for(int i=-2;i<=2;i++)a+=texture2D(s,c+vec2(float(i),float(j))/1024.0).rgb;gl_FragColor=vec4(a/25.0,1.0);}");
	math = program("precision highp float; varying vec2 c; void main(){float a=gl_FragCoord.x/240.0,b=gl_FragCoord.y/320.0,t;"
		"for(int n=0;n<64;n++){t=a*a*0.5+b*0.4;b=b*b*0.3+a*0.6+0.02;a=t+0.05;}gl_FragColor=vec4(a,b,0.0,1.0);}");
	glViewport(0, 0, W, H); glEnableVertexAttribArray(0); glEnableVertexAttribArray(1);
	glBlendFuncSeparate(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA, GL_ONE, GL_ONE_MINUS_SRC_ALPHA);

	const char *name[] = { "menu", "page", "effect", "math" };
	for (int scene = 0; scene < 4; scene++) {
		double tg = 0, tr = 0, tc = 0, pg = 0, p0, t; int worst = 0, wrong = 0;
		for (int f = -5; f < frames; f++) {	/* the first five compile and warm up: not timed */
			int top = 8 + f * 3 % 600; if (top < 8) top = 8;
			t = now(CLOCK_MONOTONIC); p0 = now(CLOCK_PROCESS_CPUTIME_ID);
			draw(scene, f, top);
			glFinish();
			double t1 = now(CLOCK_MONOTONIC), p1 = now(CLOCK_PROCESS_CPUTIME_ID);
			glReadPixels(0, 0, W, H, GL_RGBA, GL_UNSIGNED_BYTE, gpu);
			double t2 = now(CLOCK_MONOTONIC);
			if (scene == 3) math_cpu();
			else if (scene == 2) blur_cpu(top);
			else if (scene) for (int y = 0; y < H; y++) memcpy(&cpu[y * W], &page[(top + y) * PAGE + 100], W * 4);
			else { for (int i = 0; i < W * H; i++) cpu[i] = 0xff333333; quads_cpu(atlas, T); }
			double t3 = now(CLOCK_MONOTONIC);
			if (f >= 0) { tg += t1 - t; pg += p1 - p0; tr += t2 - t1; tc += t3 - t2; }
			for (int i = 0; i < W * H; i++) for (int k = 0; k < 32; k += 8) {
				int e = abs((int)(cpu[i] >> k & 255) - (int)(gpu[i] >> k & 255));
				if (e > worst) worst = e;
				if (e > 3) { wrong++; break; }
			}
		}
		/* the same frames without waiting for each one, as a program that keeps the chip busy */
		t = now(CLOCK_MONOTONIC); p0 = now(CLOCK_PROCESS_CPUTIME_ID);
		for (int f = 0; f < frames; f++) { draw(scene, f, 8 + f * 3 % 600); glFlush(); }
		double pp = now(CLOCK_PROCESS_CPUTIME_ID) - p0; glFinish(); t = now(CLOCK_MONOTONIC) - t;
		if (glGetError()) die(name[scene]);
		bad |= wrong != 0;
		printf("%s %-6s chip %.2f ms (processor busy %.2f), without waiting %.2f ms (busy %.2f), read back %.2f ms, processor alone %.2f ms; largest difference %d, wrong pixels %d of %d\n",
		       wrong ? "FAIL" : "PASS", name[scene], tg / frames, pg / frames, t / frames, pp / frames, tr / frames, tc / frames, worst, wrong, (frames + 5) * W * H);
	}
	struct rusage u; getrusage(RUSAGE_SELF, &u);
	printf("memory %ld MiB, processor time in the kernel %.2f s\n", u.ru_maxrss / 1024, u.ru_stime.tv_sec + u.ru_stime.tv_usec / 1e6);
	return bad;
}
