// Networking (out of scope: online play/friends/store/cloud saves): all hooked up as "network unavailable", the game takes the offline branch.
// Cuts: nifm reports no network; socket only hooks up Initialize (returns success, creates no session), the rest of socket/ssl/friends are hooked up as failures when they come into use.
#include "hle.h"
#include <stdatomic.h>
#ifndef DM_GAME_NET_LOOPBACK
#define DM_GAME_NET_LOOPBACK 0   // synthetic test profiles without the generated header row
#endif
// Run #32 (Guilty Gear Strive): the recv-packet crash repeated at main+0xc337f0 with NO Socket()
// call ever logged, disproving "Socket returned -1" as the gate: creation is refused earlier,
// before Socket(), most plausibly by nifm reporting no network / no primary IP, and the engine
// hands back a null socket object anyway. Profiles with net_loopback report a loopback-only
// network (available, primary IP 127.0.0.1) so creation proceeds to the local UDP descriptor
// below; no host socket is opened and nothing can arrive, so the game stays offline. Every net
// gate logs its first call, so the next boot log names the gate either way.
static void net_log_once(_Atomic int *logged, const char *what) {
    if (!atomic_exchange(logged, 1)) LOG("net: %s (net_loopback=%d)", what, DM_GAME_NET_LOOPBACK);
}
int dm_net_loopback(void) { return DM_GAME_NET_LOOPBACK; }   // hle_offline.c gates (ldn, ipconfig, plain BSD)
int dm_nifm_primary_ip(uint32_t *a) {   // also hle_offline.c's SDK 10 overload
    static _Atomic int logged; net_log_once(&logged, "nifm GetCurrentPrimaryIpAddress");
    if (!DM_GAME_NET_LOOPBACK) { if (a) *a = 0; return RES_FAIL; }
    if (a) *a = 0x0100007fu;   // 127.0.0.1, network-order bytes
    return RES_OK;
}
// Run #33: nifm/socket Initialize succeeded and IsNetworkAvailable/GetIp/Socket were still never
// called, so the gate is another unlogged offline answer (ipconfig, request submission, ldn, the
// resolver, or plain BSD socket()). For net_loopback every one of those now answers as a present
// loopback-only network and logs its first call; other profiles keep the offline answers.
int dm_nifm_ipconfig(uint32_t *a, uint32_t *b, uint32_t *c, uint32_t *d, uint32_t *e) {
    static _Atomic int logged; net_log_once(&logged, "nifm GetCurrentIpConfigInfo");
    uint32_t *p[5] = {a, b, c, d, e};
    static const uint32_t lo[5] = {0x0100007fu, 0x000000ffu, 0x0100007fu, 0x0100007fu, 0};   // 127.0.0.1, 255.0.0.0, gateway, dns, dns2 (network-order bytes)
    for (int i = 0; i < 5; i++) if (p[i]) *p[i] = DM_GAME_NET_LOOPBACK ? lo[i] : 0;
    return DM_GAME_NET_LOOPBACK ? RES_OK : RES_FAIL;
}
void dm_nifm_submit_wait(void);   // below, beside the hold state

HLE_FORCE("_ZN2nn6socket10InitializeERKNS0_6ConfigE", "connects to the bsd socket service; offline, creates no session (cut)", Result, h_socket_Initialize, const void *cfg) { (void)cfg; static _Atomic int l; net_log_once(&l, "socket Initialize(Config)"); return RES_OK; }
HLE_FORCE("_ZN2nn4nifm10InitializeEv", "connects to the nifm network management service; offline (cut)", Result, h_nifm_Initialize, void) { static _Atomic int l; net_log_once(&l, "nifm Initialize"); return RES_OK; }
// The request is asynchronous on Horizon: SubmitNetworkRequest only hands it to the nifm service, and IsNetworkRequestOnHold stays true until the service has evaluated it, so a query
// right after the submission finds it on hold. Pikmin 4 (Unreal Engine 4.26, main+0x203f3b0) relies on that: it starts its BCAT thread, whose Run (main+0x203f510) sets its status
// to 2, submits, waits while on hold and sets 6 (done, offline), and only then stores status 1 itself; answered at once, a thread that ran first finished before that store, the 1 stayed,
// and the boot state machine (main+0x1f2f764, state 7) waited for the status forever at the black loading screen (about 1 boot in 6, 3 in 4 with four at once). Pikmin 4 sleeps 10 ms
// between its queries, so a request that is on hold at the first query is all it needs.
// Each query is an IPC to the nifm service on Horizon, which evaluates the request as it serves them (offline, a rejection), so the request is on hold for the first query after
// the submission and settled at the next. The hold used to be 50 ms of host time: Hades' NetworkPollThread (main+0x27aaa0) polls with SleepThread(0) and cancels after 2,000
// queries, 2,000 IPCs on the Switch but 0.1 ms here, so it cancelled and submitted again forever (1.17 billion queries a minute, a host core). Its stamp, now_ns() | 1, also read
// as settled at once whenever the next query came within the same 42 ns clock tick (30% of Hades' submissions)
static _Atomic int g_nifm_hold;   // queries the pending request still answers "on hold" (0 = none, or settled)
HLE_FORCE("_ZN2nn4nifm20SubmitNetworkRequestEv", "offline: the request is on hold for the first query, then settles as unavailable", void, h_nifm_Submit, void) { static _Atomic int l; net_log_once(&l, "nifm SubmitNetworkRequest"); atomic_store(&g_nifm_hold, 1); }
void dm_nifm_submit_wait(void) { static _Atomic int l; net_log_once(&l, "nifm SubmitNetworkRequestAndWait"); atomic_store(&g_nifm_hold, 0); }
HLE_FORCE("_ZN2nn4nifm20CancelNetworkRequestEv", "offline: drops the pending request", void, h_nifm_Cancel, void) { atomic_store(&g_nifm_hold, 0); }
HLE_FORCE("_ZN2nn4nifm22IsNetworkRequestOnHoldEv", "offline: on hold for the first query after the submission", int, h_nifm_OnHold, void) {
    int h = atomic_load(&g_nifm_hold);
    while (h > 0 && !atomic_compare_exchange_weak(&g_nifm_hold, &h, h - 1)) {}
    return h > 0;
}
HLE_FORCE("_ZN2nn4nifm18IsNetworkAvailableEv", "offline: the network is always unavailable", int, h_nifm_Available, void) { static _Atomic int l; net_log_once(&l, "nifm IsNetworkAvailable"); return DM_GAME_NET_LOOPBACK ? 1 : 0; }
HLE_FORCE("_ZN2nn4nifm31HandleNetworkRequestErrorResultEv", "offline: not resolved, shows no system network screen; loopback: resolved", unsigned, h_nifm_HandleErr, void) { static _Atomic int l; net_log_once(&l, "nifm HandleNetworkRequestErrorResult"); return DM_GAME_NET_LOOPBACK ? 1u : 0u; }
HLE_FORCE("_ZN2nn4nifm26GetCurrentPrimaryIpAddressEPNS_6socket6InAddrE", "offline: no IP", Result, h_nifm_GetIp, uint32_t *a) { return dm_nifm_primary_ip(a); }
HLE_FORCE("_ZN2nn4nifm22GetCurrentProxySettingEPNS0_12ProxySettingE", "offline: no proxy setting", Result, h_nifm_GetProxy, void *p) { (void)p; return RES_FAIL; }
HLE_FORCE("nnsslInitialize", "connects to the ssl service; the network library's global init needs it to succeed, offline creates no session (cut)", Result, h_ssl_Initialize, void) { return RES_OK; }
HLE_FORCE("nnsslFinalize", "pairs with nnsslInitialize (cut)", Result, h_ssl_Finalize, void) { return RES_OK; }

// ---------- socket: offline, except a process-local UDP socket that never receives ----------
// Not cut: Inet* / nnsocketInet* byte order and address text conversion (pure computation).
// A game may create its UDP socket and receive thread during startup, before any online check, and
// dereference the socket object without testing creation failure: Guilty Gear Strive (run #30) presents
// frames, starts audio, then crashes on the GameThread at main+0xc337f0 with x1/x5/x20 = 0 beside an
// object holding the string "recv packet", after SystemWatcher/ThreadPool creation and with no EOS stub
// ever called. Returning -1/ENETDOWN from Socket() makes UE's socket subsystem hand back a null socket.
// So AF_INET/SOCK_DGRAM creation succeeds with a local descriptor: bind/connect/options succeed, sends
// are dropped as if sent, receives wait briefly and report EAGAIN, poll/select time out. No host socket
// is opened and nothing can arrive, so the game stays offline; TCP and other families still fail ENETDOWN.
#define SK_ENETDOWN 50                  // Horizon sockets use FreeBSD error codes
#define SK_EAGAIN 35
#define SK_FD_BASE 512
#define SK_MAX 64
static __thread int t_skerr = SK_ENETDOWN;
static int sk_fail(void) { t_skerr = SK_ENETDOWN; return -1; }
void dm_guest_sleep_ns(int64_t ns);
static _Atomic int g_sk_used[SK_MAX];   // 1 = a local UDP descriptor is open
static uint16_t g_sk_port[SK_MAX];      // bound port, network order, for GetSockName
static int sk_is_local(int s) { return s >= SK_FD_BASE && s < SK_FD_BASE + SK_MAX && atomic_load(&g_sk_used[s - SK_FD_BASE]); }
// Exported dm_sk_* helpers: hle_offline.c's plain sockaddr/int overloads route here too, so both
// overload families share the one local-UDP table (a game may use either; UE uses both across SDKs).
int dm_sk_socket(int family, int type, int proto) {
    static _Atomic int logged;
    if (!atomic_exchange(&logged, 1)) LOG("socket: Socket(family=%d type=%d proto=%d) (local UDP succeeds offline, the rest ENETDOWN)", family, type, proto);
    if (family != 2 || (type & 0xf) != 2) return sk_fail();   // AF_INET, SOCK_DGRAM (type may carry SOCK_NONBLOCK/CLOEXEC bits)
    for (int i = 0; i < SK_MAX; i++) {
        int want = 0;
        if (atomic_compare_exchange_strong(&g_sk_used[i], &want, 1)) { g_sk_port[i] = 0; t_skerr = 0; return SK_FD_BASE + i; }
    }
    return sk_fail();
}
int dm_sk_bind(int s, const void *a, unsigned n) {
    static _Atomic int logged;
    if (!atomic_exchange(&logged, 1)) LOG("socket: Bind(fd=%d len=%u) -> %s", s, n, sk_is_local(s) ? "ok (local UDP)" : "ENETDOWN");
    if (!sk_is_local(s)) return sk_fail();
    if (a && n >= 4) memcpy(&g_sk_port[s - SK_FD_BASE], (const char *)a + 2, 2);   // sockaddr_in: family, port
    t_skerr = 0; return 0;
}
#define EFD_BASE (SK_FD_BASE + SK_MAX)
#define EFD_MAX 64
static _Atomic int g_efd_used[EFD_MAX];
static _Atomic unsigned long g_efd_count[EFD_MAX];
static int sk_is_efd(int s) { return s >= EFD_BASE && s < EFD_BASE + EFD_MAX && atomic_load(&g_efd_used[s - EFD_BASE]); }
int dm_sk_close(int s) {
    if (sk_is_efd(s)) { atomic_store(&g_efd_used[s - EFD_BASE], 0); atomic_store(&g_efd_count[s - EFD_BASE], 0); t_skerr = 0; return 0; }
    if (!sk_is_local(s)) return sk_fail();
    atomic_store(&g_sk_used[s - SK_FD_BASE], 0); t_skerr = 0; return 0;
}
long dm_sk_recv(int s, unsigned long n) {
    static _Atomic int logged;
    if (!atomic_exchange(&logged, 1)) LOG("socket: Recv(fd=%d len=%lu) -> %s", s, n, sk_is_local(s) ? "EAGAIN (local UDP, nothing arrives)" : "ENETDOWN");
    if (!sk_is_local(s)) return sk_fail();
    dm_guest_sleep_ns(100 * 1000000);   // a blocking receive thread must not spin; nothing ever arrives
    t_skerr = SK_EAGAIN; return -1;
}
long dm_sk_send(int s, unsigned long n) {
    static _Atomic int logged;
    if (!atomic_exchange(&logged, 1)) LOG("socket: Send(fd=%d len=%lu) -> %s", s, n, sk_is_local(s) ? "dropped (local UDP)" : "ENETDOWN");
    if (!sk_is_local(s)) return sk_fail();
    t_skerr = 0; return (long)n;
}
int dm_sk_connect(int s, const void *a, unsigned n) { (void)a; (void)n; if (!sk_is_local(s)) return sk_fail(); t_skerr = 0; return 0; }
int dm_sk_shutdown(int s, int how) { (void)how; if (!sk_is_local(s)) return sk_fail(); t_skerr = 0; return 0; }
int dm_sk_getsockname(int s, void *a, unsigned *n) {
    if (!sk_is_local(s) || !a || !n || *n < 16) return sk_fail();
    memset(a, 0, 16); *(uint16_t *)a = 2; memcpy((char *)a + 2, &g_sk_port[s - SK_FD_BASE], 2); *n = 16; t_skerr = 0; return 0;
}
int dm_sk_getsockopt(int s, int l, int o, void *v, unsigned *n) {
    (void)l; (void)o; if (!sk_is_local(s)) return sk_fail();
    if (v && n && *n >= 4) { *(int *)v = 0; *n = 4; }
    t_skerr = 0; return 0;
}
int dm_sk_setsockopt(int s, int l, int o, const void *v, unsigned n) { (void)l; (void)o; (void)v; (void)n; if (!sk_is_local(s)) return sk_fail(); t_skerr = 0; return 0; }
int dm_sk_fcntl(int s, int c) { (void)c; if (!sk_is_local(s)) return sk_fail(); t_skerr = 0; return 0; }
int dm_sk_last_error(void) { return t_skerr; }
int dm_getaddrinfo(const char *h, void **res); static void *dm_gethostent(const char *n);
#define SKF(m, cname, ...) HLE_FORCE(m, "bsd socket service (cut): local UDP only, else -1/ENETDOWN", int, cname, __VA_ARGS__)
// Poll / Select with nothing to wait on: descriptors are -1, none, or a local UDP socket that never
// receives. POSIX and Horizon's bsd service ignore negative descriptors and wait out the timeout,
// returning 0. Failing at once made Dark Souls Remastered's network thread ("NexusRevolution Socket",
// main+0x92c7c4) spin a core at 100% on Poll(fds, 0, 33 ms), 11,000 calls a second. An endless wait on
// nothing never returns on hardware; here it returns 0 after 100 ms: a thread in a host hook pauses for
// a garbage collector (IL2CPP's, hle_thread.c) only once the hook returns, and the caller can still see
// a shutdown
void dm_guest_sleep_ns(int64_t ns);
static int sk_idle(int64_t ms) { dm_guest_sleep_ns((ms < 0 ? 100 : ms) * 1000000); return 0; }
typedef struct { int32_t fd; int16_t events, revents; } sk_pollfd;
int dm_sk_poll(void *fds, uint64_t n, int ms) {   // also hle_offline.c's plain pollfd form
    sk_pollfd *p = fds;
    for (uint64_t i = 0; i < n; i++) if (p[i].fd >= 0 && !sk_is_local(p[i].fd) && !sk_is_efd(p[i].fd)) return sk_fail();
    int ready = 0;
    for (uint64_t i = 0; i < n; i++) { p[i].revents = 0;
        if (sk_is_efd(p[i].fd) && atomic_load(&g_efd_count[p[i].fd - EFD_BASE]) > 0) { p[i].revents = p[i].events & 1; ready += p[i].revents != 0; } }
    return ready ? ready : sk_idle(ms);
}
int dm_sk_select(int nfds, const uint64_t *r, const uint64_t *w, const uint64_t *e, const int64_t *tv) {   // fd_set: 1024 bits; timeval: {i64 seconds, i64 microseconds}
    const uint64_t *sets[3] = {r, w, e};
    for (int k = 0; k < 3; k++) for (int fd = 0; sets[k] && fd < nfds && fd < 1024; fd++)
        if ((sets[k][fd >> 6] >> (fd & 63) & 1) && !sk_is_local(fd) && !sk_is_efd(fd)) return sk_fail();
    return sk_idle(tv ? tv[0] * 1000 + tv[1] / 1000 : -1);
}
SKF("_ZN2nn6socket6SocketENS0_6FamilyENS0_4TypeENS0_8ProtocolE", h_sk_Socket, int a, int b, int c) { return dm_sk_socket(a, b, c); }
SKF("_ZN2nn6socket4BindEiPKNS0_8SockAddrEj", h_sk_Bind, int s, const void *a, unsigned n) { return dm_sk_bind(s, a, n); }
SKF("_ZN2nn6socket7ConnectEiPKNS0_8SockAddrEj", h_sk_Connect, int s, const void *a, unsigned n) { return dm_sk_connect(s, a, n); }
SKF("_ZN2nn6socket6ListenEii", h_sk_Listen, int s, int n) { (void)s; (void)n; return sk_fail(); }
SKF("_ZN2nn6socket6AcceptEiPNS0_8SockAddrEPj", h_sk_Accept, int s, void *a, unsigned *n) { (void)s; (void)a; (void)n; return sk_fail(); }
SKF("_ZN2nn6socket5CloseEi", h_sk_Close, int s) { return dm_sk_close(s); }
SKF("_ZN2nn6socket11GetPeerNameEiPNS0_8SockAddrEPj", h_sk_GetPeerName, int s, void *a, unsigned *n) { (void)s; (void)a; (void)n; return sk_fail(); }
SKF("_ZN2nn6socket11GetSockNameEiPNS0_8SockAddrEPj", h_sk_GetSockName, int s, void *a, unsigned *n) { return dm_sk_getsockname(s, a, n); }
SKF("_ZN2nn6socket10GetSockOptEiNS0_5LevelENS0_6OptionEPvPj", h_sk_GetSockOpt, int s, int l, int o, void *v, unsigned *n) { return dm_sk_getsockopt(s, l, o, v, n); }
SKF("_ZN2nn6socket10SetSockOptEiNS0_5LevelENS0_6OptionEPKvj", h_sk_SetSockOpt, int s, int l, int o, const void *v, unsigned n) { return dm_sk_setsockopt(s, l, o, v, n); }
SKF("_ZN2nn6socket5FcntlEiNS0_12FcntlCommandEz", h_sk_Fcntl, int s, int c) { return dm_sk_fcntl(s, c); }
SKF("_ZN2nn6socket4PollEPNS0_6PollFdEmi", h_sk_Poll, void *f, unsigned long n, int t) { return dm_sk_poll(f, n, t); }
SKF("_ZN2nn6socket6SelectEiPNS0_5FdSetES2_S2_PNS0_7TimeValE", h_sk_Select, int n, void *r, void *w, void *e, void *t) { return dm_sk_select(n, r, w, e, t); }
// EventFd: a process-local counter descriptor (WavyPorts' offline BSD service supplies the same;
// engines wake their own receive threads with it). Read drains the counter, write adds to it.
SKF("_ZN2nn6socket7EventFdEmNS0_12EventFdFlagsE", h_sk_EventFd, unsigned long v, int f) {
    (void)f; static _Atomic int l; net_log_once(&l, "socket EventFd");
    for (int i = 0; i < EFD_MAX; i++) { int want = 0;
        if (atomic_compare_exchange_strong(&g_efd_used[i], &want, 1)) { atomic_store(&g_efd_count[i], v); t_skerr = 0; return EFD_BASE + i; } }
    return sk_fail();
}
SKF("_ZN2nn6socket11EventFdReadEiPm", h_sk_EventFdRead, int s, unsigned long *v) {
    if (!sk_is_efd(s) || !v) return sk_fail();
    *v = atomic_exchange(&g_efd_count[s - EFD_BASE], 0); t_skerr = 0; return 0;
}
SKF("_ZN2nn6socket12EventFdWriteEim", h_sk_EventFdWrite, int s, unsigned long v) {
    if (!sk_is_efd(s)) return sk_fail();
    atomic_fetch_add(&g_efd_count[s - EFD_BASE], v); t_skerr = 0; return 0;
}
SKF("_ZN2nn6socket17ResolverGetOptionEPNS0_14ResolverOptionENS0_17ResolverOptionKeyE", h_sk_ResGet, void *o, int k) { (void)o; (void)k; return sk_fail(); }
SKF("_ZN2nn6socket17ResolverSetOptionERKNS0_14ResolverOptionE", h_sk_ResSet, const void *o) { (void)o; return sk_fail(); }
HLE_FORCE("_ZN2nn6socket4RecvEiPvmNS0_7MsgFlagE", "bsd socket service (cut): local UDP EAGAIN", long, h_sk_Recv, int s, void *b, unsigned long n, int f) { (void)b; (void)f; return dm_sk_recv(s, n); }
HLE_FORCE("_ZN2nn6socket8RecvFromEiPvmNS0_7MsgFlagEPNS0_8SockAddrEPj", "bsd socket service (cut): local UDP EAGAIN", long, h_sk_RecvFrom, int s, void *b, unsigned long n, int f, void *a, unsigned *al) { (void)b; (void)f; (void)a; (void)al; return dm_sk_recv(s, n); }
HLE_FORCE("_ZN2nn6socket4SendEiPKvmNS0_7MsgFlagE", "bsd socket service (cut): local UDP dropped", long, h_sk_Send, int s, const void *b, unsigned long n, int f) { (void)b; (void)f; return dm_sk_send(s, n); }
HLE_FORCE("_ZN2nn6socket6SendToEiPKvmNS0_7MsgFlagEPKNS0_8SockAddrEj", "bsd socket service (cut): local UDP dropped", long, h_sk_SendTo, int s, const void *b, unsigned long n, int f, const void *a, unsigned al) { (void)b; (void)f; (void)a; (void)al; return dm_sk_send(s, n); }
HLE_FORCE("_ZN2nn6socket11GetAddrInfoEPKcS2_PKNS0_8AddrInfoEPPS3_", "name resolution (cut): EAI_FAIL", int, h_sk_GetAddrInfo, const char *h, const char *s, const void *hint, void **res) {
    (void)s; (void)hint; return dm_getaddrinfo(h, res);
}
HLE_FORCE("_ZN2nn6socket12FreeAddrInfoEPNS0_8AddrInfoE", "pairs with GetAddrInfo (cut)", void, h_sk_FreeAddrInfo, void *ai) { (void)ai; }
HLE_FORCE("_ZN2nn6socket16GetHostEntByNameEPKcPKNS0_14ResolverOptionEm", "name resolution (cut): NULL", void *, h_sk_GetHostEnt, const char *n, const void *o, unsigned long c) { (void)o; (void)c; static _Atomic int l; if (!atomic_exchange(&l, 1)) LOG("net: socket GetHostEntByName(%.32s) -> NULL", n ? n : "(null)"); t_skerr = SK_ENETDOWN; return NULL; }
HLE_FORCE("_ZN2nn6socket12GetLastErrorEv", "socket error code kept by the host", int, h_sk_GetLastError, void) { return t_skerr; }
// C interface
SKF("nnsocketSocket", h_nsk_Socket, int a, int b, int c) { return dm_sk_socket(a, b, c); }
SKF("nnsocketBind", h_nsk_Bind, int s, const void *a, unsigned n) { return dm_sk_bind(s, a, n); }
SKF("nnsocketConnect", h_nsk_Connect, int s, const void *a, unsigned n) { return dm_sk_connect(s, a, n); }
SKF("nnsocketClose", h_nsk_Close, int s) { return dm_sk_close(s); }
SKF("nnsocketGetPeerName", h_nsk_GetPeerName, int s, void *a, unsigned *n) { (void)s; (void)a; (void)n; return sk_fail(); }
SKF("nnsocketGetSockName", h_nsk_GetSockName, int s, void *a, unsigned *n) { return dm_sk_getsockname(s, a, n); }
SKF("nnsocketGetSockOpt", h_nsk_GetSockOpt, int s, int l, int o, void *v, unsigned *n) { return dm_sk_getsockopt(s, l, o, v, n); }
SKF("nnsocketSetSockOpt", h_nsk_SetSockOpt, int s, int l, int o, const void *v, unsigned n) { return dm_sk_setsockopt(s, l, o, v, n); }
SKF("nnsocketFcntl", h_nsk_Fcntl, int s, int c) { return dm_sk_fcntl(s, c); }
SKF("nnsocketPoll", h_nsk_Poll, void *f, unsigned long n, int t) { return dm_sk_poll(f, n, t); }
SKF("nnsocketResolverGetOption", h_nsk_ResGet, void *o, int k) { (void)o; (void)k; return sk_fail(); }
SKF("nnsocketResolverSetOption", h_nsk_ResSet, const void *o) { (void)o; return sk_fail(); }
HLE_FORCE("nnsocketRecv", "bsd socket service (cut): local UDP EAGAIN", long, h_nsk_Recv, int s, void *b, unsigned long n, int f) { (void)b; (void)f; return dm_sk_recv(s, n); }
HLE_FORCE("nnsocketRecvFrom", "bsd socket service (cut): local UDP EAGAIN", long, h_nsk_RecvFrom, int s, void *b, unsigned long n, int f, void *a, unsigned *al) { (void)b; (void)f; (void)a; (void)al; return dm_sk_recv(s, n); }
HLE_FORCE("nnsocketSend", "bsd socket service (cut): local UDP dropped", long, h_nsk_Send, int s, const void *b, unsigned long n, int f) { (void)b; (void)f; return dm_sk_send(s, n); }
HLE_FORCE("nnsocketSendTo", "bsd socket service (cut): local UDP dropped", long, h_nsk_SendTo, int s, const void *b, unsigned long n, int f, const void *a, unsigned al) { (void)b; (void)f; (void)a; (void)al; return dm_sk_send(s, n); }
HLE_FORCE("nnsocketGetHostByNameWithOptions", "name resolution: loopback under net_loopback, else NULL", void *, h_nsk_GetHost, const char *n, const void *o, unsigned long c) { (void)o; (void)c; return dm_gethostent(n); }
HLE_FORCE("nnsocketGetLastErrno", "socket error code kept by the host", int, h_nsk_GetErrno, void) { return t_skerr; }
HLE_FORCE("nnsocketSetLastErrno", "socket error code kept by the host", void, h_nsk_SetErrno, int e) { t_skerr = e; }

// Resolver under net_loopback: every name is 127.0.0.1, so a local-address lookup (UE's
// GetLocalHostAddr) succeeds instead of handing back a null address/socket. Static storage, never freed.
typedef struct { int flags, family, socktype, protocol; unsigned addrlen; void *addr; char *canon; void *next; } dm_addrinfo;
static uint8_t g_lo_sockaddr[16] = {16, 2, 0, 0, 127, 0, 0, 1};
static dm_addrinfo g_lo_ai = {0, 2, 2, 17, 16, g_lo_sockaddr, (char *)"localhost", NULL};
int dm_getaddrinfo(const char *h, void **res) {
    static _Atomic int l; if (!atomic_exchange(&l, 1)) LOG("net: GetAddrInfo(%.32s) -> %s", h ? h : "(null)", DM_GAME_NET_LOOPBACK ? "127.0.0.1 (loopback)" : "EAI_FAIL");
    if (!DM_GAME_NET_LOOPBACK) { if (res) *res = NULL; return 4; }
    if (res) *res = &g_lo_ai;
    return 0;
}
static void *dm_gethostent(const char *n) {
    static char *aliases[] = {NULL}; static uint8_t addr[4] = {127, 0, 0, 1}; static char *addrs[] = {(char *)addr, NULL};
    static struct { char *name, **aliases; int addrtype, length; char **addr_list; } he = {(char *)"localhost", aliases, 2, 4, addrs};
    static _Atomic int l; if (!atomic_exchange(&l, 1)) LOG("net: GetHostEntByName(%.32s) -> %s", n ? n : "(null)", DM_GAME_NET_LOOPBACK ? "127.0.0.1 (loopback)" : "NULL");
    if (!DM_GAME_NET_LOOPBACK) { t_skerr = SK_ENETDOWN; return NULL; }
    return &he;
}
// Plain BSD C names (sdk libc): an engine may create its socket here instead of nn::socket, which
// no log would have shown. Same local-UDP table; close/fcntl stay generic and are not taken over.
HLE_FORCE("socket", "plain BSD socket: local UDP only, else -1/ENETDOWN", int, h_bsd_Socket, int a, int b, int c) { return dm_sk_socket(a, b, c); }
HLE_FORCE("bind", "plain BSD bind: local UDP only", int, h_bsd_Bind, int s, const void *a, unsigned n) { return dm_sk_bind(s, a, n); }
HLE_FORCE("connect", "plain BSD connect: local UDP only", int, h_bsd_Connect, int s, const void *a, unsigned n) { return dm_sk_connect(s, a, n); }
HLE_FORCE("shutdown", "plain BSD shutdown: local UDP only", int, h_bsd_Shutdown, int s, int h) { return dm_sk_shutdown(s, h); }
HLE_FORCE("getsockname", "plain BSD getsockname: local UDP only", int, h_bsd_GetSockName, int s, void *a, unsigned *n) { return dm_sk_getsockname(s, a, n); }
HLE_FORCE("getsockopt", "plain BSD getsockopt: local UDP only", int, h_bsd_GetSockOpt, int s, int l, int o, void *v, unsigned *n) { return dm_sk_getsockopt(s, l, o, v, n); }
HLE_FORCE("setsockopt", "plain BSD setsockopt: local UDP only", int, h_bsd_SetSockOpt, int s, int l, int o, const void *v, unsigned n) { return dm_sk_setsockopt(s, l, o, v, n); }
HLE_FORCE("recv", "plain BSD recv: local UDP EAGAIN", long, h_bsd_Recv, int s, void *b, unsigned long n, int f) { (void)b; (void)f; return dm_sk_recv(s, n); }
HLE_FORCE("recvfrom", "plain BSD recvfrom: local UDP EAGAIN", long, h_bsd_RecvFrom, int s, void *b, unsigned long n, int f, void *a, unsigned *al) { (void)b; (void)f; (void)a; (void)al; return dm_sk_recv(s, n); }
HLE_FORCE("send", "plain BSD send: local UDP dropped", long, h_bsd_Send, int s, const void *b, unsigned long n, int f) { (void)b; (void)f; return dm_sk_send(s, n); }
HLE_FORCE("sendto", "plain BSD sendto: local UDP dropped", long, h_bsd_SendTo, int s, const void *b, unsigned long n, int f, const void *a, unsigned al) { (void)b; (void)f; (void)a; (void)al; return dm_sk_send(s, n); }
HLE_FORCE("getaddrinfo", "plain BSD resolver: loopback under net_loopback, else EAI_FAIL", int, h_bsd_GetAddrInfo, const char *h, const char *s, const void *hint, void **res) { (void)s; (void)hint; return dm_getaddrinfo(h, res); }
HLE_FORCE("freeaddrinfo", "plain BSD resolver: static loopback result, nothing to free", void, h_bsd_FreeAddrInfo, void *ai) { (void)ai; }
HLE_FORCE("gethostbyname", "plain BSD resolver: loopback under net_loopback, else NULL", void *, h_bsd_GetHostByName, const char *n) { return dm_gethostent(n); }

// ---------- ssl: offline, Initialize succeeds (the network library's global initialization depends on it), everything else that contacts the service fails ----------
// Not cut: Context / Connection construction and destruction, Context::GetContextId (only read and write game objects).
#define SSF(m, cname, ...) HLE_FORCE(m, "ssl service (cut): fails", Result, cname, __VA_ARGS__)
HLE_FORCE("_ZN2nn3ssl10InitializeEv", "same as nnsslInitialize: succeeds, creates no session (cut)", Result, h_ssl_InitCpp, void) { return RES_OK; }
HLE_FORCE("_ZN2nn3ssl8FinalizeEv", "pairs with Initialize (cut)", Result, h_ssl_FinCpp, void) { return RES_OK; }
SSF("_ZN2nn3ssl7Context6CreateENS1_10SslVersionE", h_ssl_CtxCreate, void *self, int v) { (void)self; (void)v; return RES_FAIL; }
SSF("_ZN2nn3ssl7Context7DestroyEv", h_ssl_CtxDestroy, void *self) { (void)self; return RES_FAIL; }
SSF("_ZN2nn3ssl7Context19RegisterInternalPkiEPmNS1_11InternalPkiE", h_ssl_CtxRegPki, void *self, uint64_t *id, int p) { (void)self; (void)id; (void)p; return RES_FAIL; }
SSF("_ZN2nn3ssl7Context9RemovePkiEm", h_ssl_CtxRemovePki, void *self, uint64_t id) { (void)self; (void)id; return RES_FAIL; }
SSF("_ZN2nn3ssl14BuiltInManager28GetBuiltInCertificateBufSizeEPjPNS0_15CaCertificateIdEj", h_ssl_BiBufSize, uint32_t *o, void *ids, unsigned n) { (void)ids; (void)n; if (o) *o = 0; return RES_FAIL; }
SSF("_ZN2nn3ssl14BuiltInManager22GetBuiltInCertificatesEPPNS1_22BuiltInCertificateInfoEPhjPNS0_15CaCertificateIdEj", h_ssl_BiCerts, void **o, uint8_t *b, unsigned bs, void *ids, unsigned n) { (void)o; (void)b; (void)bs; (void)ids; (void)n; return RES_FAIL; }
SSF("_ZN2nn3ssl10Connection6CreateEPNS0_7ContextE", h_ssl_CnCreate, void *self, void *ctx) { (void)self; (void)ctx; return RES_FAIL; }
SSF("_ZN2nn3ssl10Connection7DestroyEv", h_ssl_CnDestroy, void *self) { (void)self; return RES_FAIL; }
SSF("_ZN2nn3ssl10Connection11DoHandshakeEv", h_ssl_CnHandshake, void *self) { (void)self; return RES_FAIL; }
SSF("_ZN2nn3ssl10Connection11SetHostNameEPKcj", h_ssl_CnHost, void *self, const char *h, unsigned n) { (void)self; (void)h; (void)n; return RES_FAIL; }
SSF("_ZN2nn3ssl10Connection9SetIoModeENS1_6IoModeE", h_ssl_CnIoMode, void *self, int m) { (void)self; (void)m; return RES_FAIL; }
SSF("_ZN2nn3ssl10Connection19SetSessionCacheModeENS1_16SessionCacheModeE", h_ssl_CnCache, void *self, int m) { (void)self; (void)m; return RES_FAIL; }
SSF("_ZN2nn3ssl10Connection19SetSocketDescriptorEi", h_ssl_CnSock, void *self, int s) { (void)self; (void)s; return RES_FAIL; }
SSF("_ZN2nn3ssl10Connection12GetLastErrorEPNS_6ResultE", h_ssl_CnLastErr, void *self, uint32_t *r) { (void)self; if (r) *r = RES_FAIL; return RES_FAIL; }
SSF("_ZN2nn3ssl10Connection18GetVerifyCertErrorEPNS_6ResultE", h_ssl_CnVerifyErr, void *self, uint32_t *r) { (void)self; if (r) *r = RES_FAIL; return RES_FAIL; }
SSF("_ZN2nn3ssl10Connection4PeekEPcPij", h_ssl_CnPeek, void *self, char *b, int *o, unsigned n) { (void)self; (void)b; (void)n; if (o) *o = 0; return RES_FAIL; }
SSF("_ZN2nn3ssl10Connection4PollEPNS1_9PollEventES3_j", h_ssl_CnPoll, void *self, void *o, void *i, unsigned t) { (void)self; (void)o; (void)i; (void)t; return RES_FAIL; }
HLE_FORCE("_ZN2nn3ssl10Connection4ReadEPcj", "ssl service (cut): read returns -1", int, h_ssl_CnRead, void *self, char *b, unsigned n) { (void)self; (void)b; (void)n; return -1; }
HLE_FORCE("_ZN2nn3ssl10Connection5WriteEPKcj", "ssl service (cut): write returns -1", int, h_ssl_CnWrite, void *self, const char *b, unsigned n) { (void)self; (void)b; (void)n; return -1; }
// C interface: all return nnResult. Keep the real argument lists: these are called
// from guest code through forced symbol resolution, and output parameters must be
// initialized even when the offline implementation returns an error.
#define NSSL_OUT_MIN 0x1000000ULL
static void nssl_zero_u32(uintptr_t p) {
    if (p >= NSSL_OUT_MIN && (p & 3u) == 0) *(uint32_t *)p = 0;
}
static void nssl_zero_u64(uintptr_t p) {
    if (p >= NSSL_OUT_MIN && (p & 7u) == 0) *(uint64_t *)p = 0;
}
static void nssl_zero_count_or_size(uintptr_t a2, uintptr_t a3) {
    // SDK Read/Write/Peek use (connection, buffer, outCount, size). Some SDK
    // revisions expose the final two values in the opposite order; distinguish
    // the guest pointer from the small byte count without dereferencing a size.
    uintptr_t out = a2 >= NSSL_OUT_MIN ? a2 : (a3 >= NSSL_OUT_MIN ? a3 : 0);
    nssl_zero_u32(out);
}
HLE_FORCE("nnsslConnectionCreate", "offline SSL: preserve the C API ABI and report unavailable", Result, h_nssl_Create, void *obj, void *ctx) { (void)obj; (void)ctx; return RES_FAIL; }
HLE_FORCE("nnsslConnectionDestroy", "offline SSL: preserve the C API ABI and report unavailable", Result, h_nssl_Destroy, void *obj) { (void)obj; return RES_FAIL; }
HLE_FORCE("nnsslConnectionDoHandshakeWithCertBuffer", "offline SSL: preserve the C API ABI and report unavailable", Result, h_nssl_Handshake, void *obj, const void *cert, uint32_t cert_size) { (void)obj; (void)cert; (void)cert_size; return RES_FAIL; }
HLE_FORCE("nnsslConnectionGetConnectionId", "offline SSL: initialize output and report unavailable", Result, h_nssl_GetId, void *obj, uint64_t *out) { (void)obj; if (out) nssl_zero_u64((uintptr_t)out); return RES_FAIL; }
HLE_FORCE("nnsslConnectionGetNextAlpnProto", "offline SSL: initialize output and report unavailable", Result, h_nssl_GetAlpn, void *obj, void *buf, uint32_t *out_len) { (void)obj; (void)buf; if (out_len) nssl_zero_u32((uintptr_t)out_len); return RES_FAIL; }
HLE_FORCE("nnsslConnectionGetVerifyCertError", "offline SSL: initialize output and report unavailable", Result, h_nssl_VerifyErr, void *obj, uint32_t *out) { (void)obj; if (out) nssl_zero_u32((uintptr_t)out); return RES_FAIL; }
HLE_FORCE("nnsslConnectionPeek", "offline SSL: initialize byte count and report unavailable", Result, h_nssl_Peek, void *obj, void *buf, uintptr_t a2, uintptr_t a3) { (void)obj; (void)buf; nssl_zero_count_or_size(a2, a3); return RES_FAIL; }
HLE_FORCE("nnsslConnectionPending", "offline SSL: initialize pending count and report unavailable", Result, h_nssl_Pending, void *obj, uint32_t *out) { (void)obj; if (out) nssl_zero_u32((uintptr_t)out); return RES_FAIL; }
HLE_FORCE("nnsslConnectionRead", "offline SSL: initialize byte count and report unavailable", Result, h_nssl_Read, void *obj, void *buf, uintptr_t a2, uintptr_t a3) { (void)obj; (void)buf; nssl_zero_count_or_size(a2, a3); return RES_FAIL; }
HLE_FORCE("nnsslConnectionSetHostName", "offline SSL: preserve the C API ABI and report unavailable", Result, h_nssl_SetHost, void *obj, const char *host, uint32_t len) { (void)obj; (void)host; (void)len; return RES_FAIL; }
HLE_FORCE("nnsslConnectionSetIoMode", "offline SSL: preserve the C API ABI and report unavailable", Result, h_nssl_SetIo, void *obj, uint32_t mode) { (void)obj; (void)mode; return RES_FAIL; }
HLE_FORCE("nnsslConnectionSetNextAlpnProto", "offline SSL: preserve the C API ABI and report unavailable", Result, h_nssl_SetAlpn, void *obj, const char *proto, uint32_t len) { (void)obj; (void)proto; (void)len; return RES_FAIL; }
HLE_FORCE("nnsslConnectionSetOption", "offline SSL: preserve the C API ABI and report unavailable", Result, h_nssl_SetOpt, void *obj, uint32_t option, uint32_t value) { (void)obj; (void)option; (void)value; return RES_FAIL; }
HLE_FORCE("nnsslConnectionSetSessionCacheMode", "offline SSL: preserve the C API ABI and report unavailable", Result, h_nssl_SetCache, void *obj, uint32_t mode) { (void)obj; (void)mode; return RES_FAIL; }
HLE_FORCE("nnsslConnectionSetSocketDescriptor", "offline SSL: preserve the C API ABI and report unavailable", Result, h_nssl_SetSock, void *obj, int fd) { (void)obj; (void)fd; return RES_FAIL; }
HLE_FORCE("nnsslConnectionSetVerifyOption", "offline SSL: preserve the C API ABI and report unavailable", Result, h_nssl_SetVerify, void *obj, uint32_t options) { (void)obj; (void)options; return RES_FAIL; }
HLE_FORCE("nnsslConnectionWrite", "offline SSL: initialize byte count and report unavailable", Result, h_nssl_Write, void *obj, const void *buf, uintptr_t a2, uintptr_t a3) { (void)obj; (void)buf; nssl_zero_count_or_size(a2, a3); return RES_FAIL; }
HLE_FORCE("nnsslContextDestroy", "offline SSL: preserve the C API ABI and report unavailable", Result, h_nssl_CtxDestroy, void *obj) { (void)obj; return RES_FAIL; }
HLE_FORCE("nnsslContextGetContextId", "offline SSL: initialize context id and report unavailable", Result, h_nssl_CtxGetId, void *obj, uint64_t *out) { (void)obj; if (out) nssl_zero_u64((uintptr_t)out); return RES_FAIL; }
