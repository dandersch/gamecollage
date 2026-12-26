// Drive OpenAL Soft from the same clock as the game. At the cut we need
// the sample position of an already-playing loop, not a recording of it.
#define _GNU_SOURCE
#define AL_ALEXT_PROTOTYPES
#include <AL/alext.h>
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

#define REAL(name) ((typeof(&name))dlsym(RTLD_NEXT, #name))
static ALCdevice *device;
static struct { void *pcm; ALsizei size, rate; } buffers[1024];
static ALuint sources[1024];
static unsigned nsources;
static uint32_t events[4096][3], count;

static void require(int ok, const char *message) {
    if (!ok) {
        fprintf(stderr, "OpenAL capture: %s\n", message);
        _exit(2);
    }
}

ALCdevice *alcOpenDevice(const ALCchar *name) {
    (void)name;
    require(!device, "expected one device");
    device = alcLoopbackOpenDeviceSOFT(NULL);
    require(device != NULL, "no loopback device");
    return device;
}

ALCcontext *alcCreateContext(ALCdevice *dev, const ALCint *attrs) {
    require(dev == device && (!attrs || !*attrs), "expected a default context");
    const ALCint format[] = {ALC_FORMAT_CHANNELS_SOFT, ALC_STEREO_SOFT,
                             ALC_FORMAT_TYPE_SOFT, ALC_SHORT_SOFT, ALC_FREQUENCY, 48000, 0};
    return REAL(alcCreateContext)(dev, format);
}

void audio_step(uint32_t ticks) {
    static uint32_t previous;
    if (device) {
        int16_t stereo[2048];
        uint64_t frames = (uint64_t)(ticks - previous) * 48;
        while (frames) {
            int n = frames > 1024 ? 1024 : (int)frames;
            alcRenderSamplesSOFT(device, stereo, n);
            frames -= n;
        }
    }
    previous = ticks;
}

// The driver owns the samples after alBufferData returns. Keep a private
// page-aligned copy; the same coverage pass as textures selects live PCM.
void alBufferData(ALuint id, ALenum format, const ALvoid *pcm, ALsizei size, ALsizei rate) {
    REAL(alBufferData)(id, format, pcm, size, rate);
    require(id < 1024 && !buffers[id].pcm && format == AL_FORMAT_MONO16 && size > 0 && !(size % 2)
            && rate > 0, "expected static mono16 buffers");
    void *p = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_ANONYMOUS | MAP_PRIVATE, -1, 0);
    require(p != MAP_FAILED, "could not map samples");
    memcpy(p, pcm, size);
    buffers[id] = (typeof(*buffers)){p, size, rate};
}

void alGenSources(ALsizei n, ALuint *ids) {
    REAL(alGenSources)(n, ids);
    for (int i = 0; i < n; ++i) {
        unsigned j = 0;
        while (j < nsources && sources[j] != ids[i]) ++j;
        if (j != nsources) continue;
        require(nsources < 1024, "too many sources");
        sources[nsources++] = ids[i];
    }
}

void audio_snapshot(void) {
    FILE *f = fopen("openal.json", "w");
    require(f && device && nsources, "no active sources or cannot save checkpoint");
    fputs("{\"buffers\":{", f);
    const char *sep = "";
    for (unsigned i = 0; i < 1024; ++i) if (buffers[i].pcm && alIsBuffer(i)) {
        fprintf(f, "%s\"%u\":[%lu,%d,%d]", sep, i, (uintptr_t)buffers[i].pcm, buffers[i].size, buffers[i].rate);
        sep = ",";
    }
    fputs("},\"sources\":{", f);
    sep = "";
    for (unsigned i = 0; i < nsources; ++i) {
        ALuint id = sources[i];
        if (!alIsSource(id)) continue;
        ALint buffer, loop, state;
        ALfloat gain, pitch, offset;
        alGetSourcei(id, AL_BUFFER, &buffer);
        alGetSourcei(id, AL_LOOPING, &loop);
        alGetSourcei(id, AL_SOURCE_STATE, &state);
        alGetSourcef(id, AL_GAIN, &gain);
        alGetSourcef(id, AL_PITCH, &pitch);
        alGetSourcef(id, AL_SEC_OFFSET, &offset);
        require(buffer > 0 && buffer < 1024 && buffers[buffer].pcm && state != AL_PAUSED, "source state");
        fprintf(f, "%s\"%u\":{\"buffer\":%d,\"loop\":%d,\"gain\":%.9g,\"pitch\":%.9g,\"offset\":%.9g}",
                sep, id, buffer, loop, gain, pitch, state == AL_PLAYING ? offset : -1.0f);
        sep = ",";
    }
    fputs("}}\n", f);
    require(!fclose(f) && alGetError() == AL_NO_ERROR, "invalid state or write failed");
}

// Check the inputs to the new mixer against the original every frame,
// including stop/restart order and the exact float bits of gain and pitch.
static void event(ALuint id, ALenum property, ALfloat value) {
    require(count < 4096, "too many commands");
    events[count][0] = id;
    events[count][1] = property;
    memcpy(&events[count++][2], &value, 4);
}

void alSourcef(ALuint id, ALenum name, ALfloat value) {
    event(id, name, value);
    REAL(alSourcef)(id, name, value);
}

void alSourcePlay(ALuint id) { event(id, AL_PLAYING, 0); REAL(alSourcePlay)(id); }
void alSourceStop(ALuint id) { event(id, AL_STOPPED, 0); REAL(alSourceStop)(id); }
void alSourceRewind(ALuint id) { event(id, AL_INITIAL, 0); REAL(alSourceRewind)(id); }

void audio_trace(FILE *out) {
    if (out) {
        uint32_t size = count * sizeof *events;
        require(fwrite(&size, 4, 1, out) == 1 && fwrite(events, 1, size, out) == size, "trace failed");
    }
    count = 0;
}
