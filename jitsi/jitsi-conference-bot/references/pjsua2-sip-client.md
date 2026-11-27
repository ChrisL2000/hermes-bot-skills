# pjsua2 SIP client (Component 3 / ears-and-mouth, SIP leg)

Build and drive the Python SIP/RTP client that registers as `bot` to the
FreeSWITCH registrar and calls the jigasi extension. The Python binding is
`pjsua2`, built from the pjproject source tree — it has no usable PyPI wheel.

## Build from source (there is no `pip install pjproject`)

`pip install pjproject` and `pip install pjsua2` both fail: the former returns
"no matching distribution", the latter is stale/unsupported. Build the binding
from the pjsip source:

    git clone --depth 1 --branch 2.16 https://github.com/pjsip/pjproject.git
    cd pjproject
    sudo apt-get install -y swig libasound2-dev
    ./configure --enable-shared \
        --disable-video --disable-sdl --disable-ffmpeg \
        --disable-openh264 --disable-libwebrtc --disable-v4l2
    make dep && make -j$(nproc)

Then swig + install the Python module into the project venv (NOT system python):

    cd pjsip-apps/src/swig/python
    # venv must have setuptools: ./venv/bin/pip install setuptools
    swig -I../../../../pjlib/include -I../../../../pjlib-util/include \
        -I../../../../pjmedia/include -I../../../../pjsip/include \
        -I../../../../pjnath/include -c++ -w312 -threads -doxygen \
        -python -o pjsua2_wrap.cpp ../pjsua2.i
    ./venv/bin/python setup.py build && ./venv/bin/python setup.py install

`make python` does the swig + build in one step but invokes SYSTEM python3,
which has no `distutils`/`setuptools` on modern Debian and dies in setup.py.
Run swig manually and build with the venv python instead. The venv needs
`setuptools` installed first.

Finally publish the built shared libs so the runtime loader finds
`libpjsua2.so.2` (import otherwise fails with "cannot open shared object"):

    sudo cp pjproject/{pjsip,pjmedia,pjnath,pjlib,pjlib-util,third_party}/lib/*.so* /usr/local/lib/
    sudo ldconfig

Verify with `./venv/bin/python -c "import pjsua2; pjsua2.Endpoint()"` — it
must instantiate without a load error.

## Null audio device is mandatory for a headless call

A headless bot has no default sound card, and `Call.makeCall` needs an audio
device to spin up the RTP/conference bridge. Two failure modes, same root:

- Configure with `--disable-sound` (tempting headless) and makeCall aborts with
  `PJMEDIA_EAUD_NODEFDEV` ("Unable to find default audio device") because the
  sound subsystem — including its null device — was not compiled in.
- Build WITH sound but no ALSA default device present, and makeCall aborts with
  `PJMEDIA_EAUD_SYSERR` ("Unknown error from audio driver") trying to open it.

Do BOTH: build with sound enabled (hence `libasound2-dev` above, seen as
`-lasound` in the pjsua2 sample link line) AND call `setNullDev()` after
`libInit`/before `libStart`:

    ep = pj.Endpoint(); ep.libCreate(); ep.libInit(ep_cfg)
    ep.audDevManager().setNullDev()   # headless: no sound card
    ep.transportCreate(...); ep.libStart()

After this, makeCall proceeds to CALLING and exchanges INVITEs normally.

## Custom SIP header (the room name)

jigasi selects the target conference from SIP headers on the inbound INVITE:
`X-Room-Name` (property `JITSI_MEET_ROOM_HEADER_NAME`) and `X-Domain-Base`
(`JITSI_MEET_DOMAIN_BASE_HEADER_NAME`). The bot sets the room on the outbound
INVITE; the FreeSWITCH dialplan must forward it (export `sip_h_X-Room-Name`).

In pjsua2 the header goes through `CallOpParam.txOption.headers`, a
`SipHeaderVector` — NOT a string property:

    prm = pj.CallOpParam()
    hdr = pj.SipHeader(); hdr.hName = "X-Room-Name"; hdr.hValue = room
    prm.txOption.headers.push_back(hdr)
    call.makeCall("sip:jigasi@<fs-ip>", prm)

`SipTxOption` exposes `headers` (SipHeaderVector) and `targetUri`, `msgBody`,
`contentType` — there is no `headerParams`. Assigning a string to
`prm.txOption.headerParams` raises an empty `pj.Error`, not a clear message;
introspect the class with `dir()` before guessing an attribute name.
