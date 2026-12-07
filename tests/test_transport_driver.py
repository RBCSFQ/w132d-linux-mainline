# SPDX-License-Identifier: MIT
"""Check SDIO batch handling, cancellation and legacy Bluetooth framing."""
from pathlib import Path
import shutil
import unittest
from test_bluetooth_driver import function, execute

DRIVER = Path(__file__).resolve().parents[1] / 'userpatches/extensions/w132d/drivers/uwe5621ds'


@unittest.skipUnless(shutil.which('cc'), 'A host C compiler is required')
class TransportDriver(unittest.TestCase):
    def test_sdio_block_size_failure_disables_function_and_preserves_error(self):
        code = r'''
#include <assert.h>
#include <errno.h>

#define SDIOHAL_BLK_SIZE 512
#define sdiohal_err(...) ((void)0)
struct sdio_func { unsigned int num, max_blksize; };
static int enable_error, block_error, disable_error;
static int stage;

static int sdio_enable_func(struct sdio_func *func)
{
    assert(func->max_blksize == 256);
    assert(stage++ == 0);
    return enable_error;
}

static int sdio_set_block_size(struct sdio_func *func, unsigned int size)
{
    assert(func->max_blksize == 256 && size == SDIOHAL_BLK_SIZE);
    assert(stage++ == 1);
    return block_error;
}

static int sdio_disable_func(struct sdio_func *func)
{
    assert(func->max_blksize == 256);
    assert(stage++ == 2);
    return disable_error;
}
'''
        source = (DRIVER / 'unisocwcn/sdio/sdiohal_main.c').read_text()
        code += function(source, 'sdiohal_enable_func_locked')
        code += r'''
int main(void)
{
    struct sdio_func func = {1, 256};

    enable_error = -ETIMEDOUT;
    assert(sdiohal_enable_func_locked(&func) == -ETIMEDOUT);
    assert(stage == 1 && func.max_blksize == 256);

    stage = 0;
    enable_error = 0;
    block_error = -EIO;
    disable_error = -ENODEV;
    assert(sdiohal_enable_func_locked(&func) == -EIO);
    assert(stage == 3 && func.max_blksize == 256);

    stage = 0;
    block_error = 0;
    assert(sdiohal_enable_func_locked(&func) == 0);
    assert(stage == 2 && func.max_blksize == SDIOHAL_BLK_SIZE);
    return 0;
}
'''
        execute(code)

    def test_sdio_startup_checks_hardware_even_after_chip_id_is_cached(self):
        code = r'''
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef uint32_t u32;
#define CHIPID_REG 7
#define CHIP_START_RETRIES 3
#define READ_ONCE(value) (value)
#define WRITE_ONCE(value, new_value) ((value) = (new_value))
#define WCN_DEBUG(...) ((void)0)
#define WCN_INFO(...) ((void)0)
#define WCN_ERR(...) ((void)0)

static const u32 chip_id = 0x56630001;
static unsigned int reads, resets, failed_reads;

static int sprdwcn_bus_reg_read(unsigned int address, void *value, size_t len)
{
    assert(address == CHIPID_REG && len == sizeof(chip_id));
    reads++;
    if (failed_reads) {
        failed_reads--;
        *(u32 *)value = 0xff;
        return -1;
    }
    *(u32 *)value = chip_id;
    return 0;
}

static int sprdwcn_bus_hw_reset(void)
{
    resets++;
    return 0;
}
'''
        source = (DRIVER / 'unisocwcn/platform/wcn_boot.c').read_text()
        for name in ('marlin_read_wcn_chipid', 'marlin_get_wcn_chipid', 'chip_check_alive'):
            code += function(source, name) + '\n'
        code += r'''
int main(void)
{
    chip_check_alive();
    assert(reads == 1 && resets == 0);
    assert(marlin_get_wcn_chipid() == chip_id && reads == 1);

    failed_reads = 1;
    chip_check_alive();
    assert(reads == 3 && resets == 1 && failed_reads == 0);

    failed_reads = CHIP_START_RETRIES + 1;
    chip_check_alive();
    assert(reads == 4 + CHIP_START_RETRIES && resets == 1 + CHIP_START_RETRIES);
    assert(marlin_get_wcn_chipid() == chip_id);
    return 0;
}
'''
        execute(code)

    def test_loopcheck_stop_only_waits_for_other_work(self):
        code = r'''
#include <assert.h>
#include <stddef.h>
#define WCN_LOOPCHECK_INIT 0
#define WCN_LOOPCHECK_OPEN 1
#define WCN_INFO(...) ((void)0)
struct work_struct { int unused; };
struct delayed_work { struct work_struct work; };
static struct { unsigned long status; struct delayed_work work; int completion; } loopcheck;
static struct work_struct *running;
static int canceled;
static struct work_struct *current_work(void) { return running; }
static int test_bit(unsigned int bit, const unsigned long *value) { return (*value >> bit) & 1; }
static int test_and_clear_bit(unsigned int bit, unsigned long *value) {
    int set = test_bit(bit, value);
    *value &= ~(1UL << bit);
    return set;
}
static void complete_all(int *completion) { ++*completion; }
static void cancel_delayed_work_sync(struct delayed_work *work) {
    assert(running != &work->work);
    canceled++;
}
'''
        source = (DRIVER / 'unisocwcn/platform/loopcheck.c').read_text()
        code += function(source, 'stop_loopcheck')
        code += r'''
int main(void) {
    loopcheck.status = 3;
    running = &loopcheck.work.work;
    stop_loopcheck();
    assert(loopcheck.status == 1 && loopcheck.completion == 1 && canceled == 0);
    stop_loopcheck();
    assert(loopcheck.completion == 1);
    loopcheck.status = 3;
    running = NULL;
    stop_loopcheck();
    assert(loopcheck.status == 1 && loopcheck.completion == 2 && canceled == 1);
    return 0;
}
'''
        execute(code)

    def test_hci_batch_keeps_all_blocks_and_excludes_sdio_checksums(self):
        code = r'''
#include <assert.h>
#include <stdint.h>
#include <stdlib.h>
typedef uint8_t u8;
typedef uint16_t u16;
#define BT_SDIO_HEAD_LEN 4
struct mbuf_t { unsigned char *buf; unsigned int len; struct mbuf_t *next; };
static unsigned int calls, errors;
static const unsigned int lengths[] = {256, 513, 513};
static void sprd_hci_recv(const unsigned char *data, int len)
{
    assert(calls < 3 && len == (int)lengths[calls]);
    assert(data[0] == (calls ? 0xbb : 0xaa));
    calls++;
}
static void sprd_hci_rx_error(void) { errors++; }
'''
        header = (DRIVER / 'unisocwcn/include/wcn_bus.h').read_text()
        code += header[header.index('struct sdio_puh_t {'):header.index('struct bus_puh_t {')]
        source = (DRIVER / 'tty-sdio/tty.c').read_text()
        code += function(source, 'mtty_hci_rx')
        code += r'''
int main(void)
{
    struct mbuf_t blocks[2] = {0};

    for (int i = 0; i < 2; i++) {
        unsigned int len = lengths[i] + (i ? 2 : 0);
        struct sdio_puh_t *header = calloc(1, len + BT_SDIO_HEAD_LEN);
        header->len = len;
        header->check_sum = i;
        blocks[i].buf = (unsigned char *)header;
        blocks[i].len = len;
        blocks[i].buf[BT_SDIO_HEAD_LEN] = i ? 0xbb : 0xaa;
    }
    blocks[0].next = &blocks[1];
    mtty_hci_rx(blocks, 2);
    assert(calls == 2 && errors == 0);
    blocks[0].len = 1;
    mtty_hci_rx(blocks, 2);
    assert(calls == 3 && errors == 1);
    free(blocks[0].buf);
    free(blocks[1].buf);
    return 0;
}
'''
        execute(code)

    def test_bluetooth_tx_returns_one_credit_per_buffer_in_each_batch(self):
        code = r'''
#include <assert.h>
#include <stdlib.h>

#define pr_err_ratelimited(...) ((void)0)
struct mbuf_t { void *buf; struct mbuf_t *next; };
static int sem_id, returned;
static void up(int *sem) { ++*sem; }
static void kfree(void *buf) { assert(buf); free(buf); }
static int sprdwcn_bus_list_free(int chn, struct mbuf_t *head, struct mbuf_t *tail, int num)
{
    assert(chn == 3 && num > 0);
    for (int i = 0; i < num; i++, head = head->next) {
        assert(!head->buf);
        assert(i != num - 1 || head == tail);
    }
    returned += num;
    return 0;
}
'''
        code += function((DRIVER / 'tty-sdio/tty.c').read_text(), 'mtty_tx_cb')
        code += r'''
int main(void)
{
    struct mbuf_t burst[8] = {0};
    const int credits = 63;

    sem_id = credits;
    for (int batch = 0; batch < 100; batch++) {
        for (int i = 0; i < 8; i++) {
            assert(sem_id-- > 0);
            burst[i].buf = malloc(1);
            burst[i].next = i == 7 ? NULL : &burst[i + 1];
        }
        assert(mtty_tx_cb(3, burst, &burst[7], 8) == 0);
        assert(sem_id == credits);
    }
    assert(returned == 800);
    return 0;
}
'''
        execute(code)

    def test_woble_parser_drops_short_and_unrelated_events(self):
        code = r'''
#include <assert.h>
#include <stdint.h>
#include <stddef.h>
#define HCI_EVT 4
#define BT_HCI_EVT_CMD_COMPLETE 14
#define BT_HCI_EVT_CMD_STATUS 15
static struct { unsigned short opcode; int wait; } hci_cmd;
static void up(int *p) { (*p)++; }
'''
        code += function((DRIVER / 'tty-sdio/woble.c').read_text(), 'woble_data_recv')
        code += r'''
int main(void) {
    const unsigned char event[]={4,14,4,1,0x09,0xfd,0};
    hci_cmd.opcode=0xfd09;
    assert(woble_data_recv(NULL,0)==-1);
    for(int n=0;n<7;n++) assert(woble_data_recv(event,n)==-1);
    assert(!hci_cmd.wait && !woble_data_recv(event,7) && hci_cmd.wait==1);
    const unsigned char le[]={4,0x3e,1,0};
    assert(woble_data_recv(le,4)==-1 && hci_cmd.wait==1);
    const unsigned char batch[]={4,0xff,1,0,4,15,4,0,1,0x09,0xfd};
    assert(!woble_data_recv(batch,sizeof(batch)) && hci_cmd.wait==2);
    return 0;
}
'''
        execute(code)

    def test_cancel_tx_preserves_other_channels_and_returns_all_owned_nodes(self):
        code = r'''
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#define SDIO_CHN_TX_NUM 16
#define DEFINE_MUTEX(n) int n
struct sdio_puh_t { int type,subtype; };
struct mbuf_t { char *buf; struct mbuf_t *next; };
struct mchn_ops_t { int channel; int (*pop_link)(int,struct mbuf_t *,struct mbuf_t *,int); };
struct sdiohal_data_t { int tx_spinlock,tx_mbuf_num; struct {
    struct mbuf_t *mbuf_head,*mbuf_tail; int node_num;
} tx_list_head; };
static struct sdiohal_data_t sdio;
static int returned,mutex_held,spin_held;
static struct sdiohal_data_t *sdiohal_get_data(void) { return &sdio; }
static void mutex_lock(int *p) { (void)p; assert(!mutex_held);mutex_held=1; }
static void mutex_unlock(int *p) { (void)p;assert(mutex_held);mutex_held=0; }
static void spin_lock_bh(int *p) { (void)p;assert(!spin_held);spin_held=1; }
static void spin_unlock_bh(int *p) { (void)p;assert(spin_held);spin_held=0; }
static void sdiohal_atomic_sub(int n,int *p) { *p-=n; }
static int sdiohal_hwtype_to_channel(int inout,int type,int sub) { (void)inout;(void)sub;return type; }
static int pop(int channel,struct mbuf_t *head,struct mbuf_t *tail,int num) {
    assert(mutex_held && !spin_held && !tail->next);
    struct mbuf_t *node=head; int seen=0;
    while(node) { assert(((struct sdio_puh_t *)node->buf)->type==channel);seen++;node=node->next; }
    assert(seen==num); returned+=num; return 0;
}
'''
        source = (DRIVER / 'unisocwcn/sdio/sdiohal_tx.c').read_text()
        code += source[source.index('static DEFINE_MUTEX('):source.index('void sdiohal_tx_flush_channel')]
        code += function(source, 'sdiohal_tx_flush_channel')
        code += r'''
int main(void) {
    struct sdio_puh_t headers[]={{3,0},{5,0},{3,0},{5,0},{3,0}};
    struct mbuf_t nodes[5];
    for(int i=0;i<5;i++) { nodes[i].buf=(char *)&headers[i]; nodes[i].next=i<4?&nodes[i+1]:NULL; }
    sdio.tx_list_head.mbuf_head=nodes; sdio.tx_list_head.mbuf_tail=&nodes[4];
    sdio.tx_list_head.node_num=sdio.tx_mbuf_num=5;
    struct mchn_ops_t ops={.channel=3,.pop_link=pop};
    sdiohal_tx_flush_channel(&ops);
    assert(returned==3 && sdio.tx_mbuf_num==2 && sdio.tx_list_head.node_num==2);
    assert(sdio.tx_list_head.mbuf_head==&nodes[1] && nodes[1].next==&nodes[3]);
    assert(sdio.tx_list_head.mbuf_tail==&nodes[3] && !nodes[3].next);
    ops.channel=5; sdiohal_tx_flush_channel(&ops);
    assert(returned==5 && !sdio.tx_list_head.mbuf_head && !sdio.tx_list_head.mbuf_tail);
    assert(!sdio.tx_mbuf_num && !sdio.tx_list_head.node_num);
    sdiohal_tx_flush_channel(&ops); assert(returned==5);
    return 0;
}
'''
        execute(code)

    def test_reset_unregister_waits_for_the_running_owner(self):
        code = r'''
#include <assert.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdatomic.h>
#include <unistd.h>
typedef void (*marlin_reset_callback)(void *);
static marlin_reset_callback marlin_reset_func;
static void *marlin_callback_para;
static pthread_mutex_t marlin_reset_lock=PTHREAD_MUTEX_INITIALIZER;
#define mutex_lock(p) pthread_mutex_lock(p)
#define mutex_unlock(p) pthread_mutex_unlock(p)
static atomic_bool entered,released,unregistering,unregistered;
static int owner;
static void callback(void *p) {
    assert(p==&owner);atomic_store(&entered,true);
    while(!atomic_load(&released)) usleep(1000);
    assert(!atomic_load(&unregistered));
}
'''
        source = (DRIVER / 'unisocwcn/platform/wcn_boot.c').read_text()
        for name in ('marlin_reset_register_notify', 'marlin_reset_unregister_notify', 'marlin_reset_notify'):
            code += function(source, name) + '\n'
        code += r'''
static void *run_callback(void *p) { (void)p;marlin_reset_notify();return NULL; }
static void *unregister_callback(void *p) {
    (void)p;atomic_store(&unregistering,true);
    marlin_reset_unregister_notify();atomic_store(&unregistered,true);return NULL;
}
int main(void) {
    pthread_t call,remove;
    assert(!marlin_reset_register_notify(callback,&owner));
    assert(!pthread_create(&call,NULL,run_callback,NULL));
    while(!atomic_load(&entered)) usleep(1000);
    assert(!pthread_create(&remove,NULL,unregister_callback,NULL));
    while(!atomic_load(&unregistering)) usleep(1000);
    usleep(10000);assert(!atomic_load(&unregistered));
    atomic_store(&released,true);pthread_join(call,NULL);pthread_join(remove,NULL);
    assert(atomic_load(&unregistered) && !marlin_reset_func && !marlin_callback_para);
    marlin_reset_notify();return 0;
}
'''
        execute(code)

    def test_sdio_rx_pool_cleans_up_after_partial_allocation(self):
        code = r'''
#include <assert.h>
#include <errno.h>
#include <stdlib.h>

#define GFP_KERNEL 0
#define SDIOHAL_RX_NODE_NUM 4
struct mbuf_t { struct mbuf_t *next; };
struct sdiohal_list_t {
    struct mbuf_t *mbuf_head, *mbuf_tail;
    unsigned int node_num;
};
struct sdiohal_data_t {
    struct sdiohal_list_t list_rx_buf;
    struct { struct { void *page; } frag; unsigned int pagecnt_bias; } frag_ctl;
};
static struct sdiohal_data_t state;
static unsigned int available, allocated, drained;
static struct sdiohal_data_t *sdiohal_get_data(void) { return &state; }
static void *kzalloc(size_t size, int flags)
{
    assert(flags == GFP_KERNEL);
    if (allocated == available)
        return NULL;
    allocated++;
    return calloc(1, size);
}
static void kfree(void *node) { allocated--; free(node); }
static void __page_frag_cache_drain(void *page, unsigned int count)
{
    assert(page == &state && count == 2);
    drained++;
}
'''
        common = (DRIVER / 'unisocwcn/sdio/sdiohal_common.c').read_text()
        for name in ('sdiohal_rx_buf_init', 'sdiohal_rx_buf_deinit'):
            code += function(common, name) + '\n'
        code += r'''
int main(void)
{
    for (available = 0; available <= SDIOHAL_RX_NODE_NUM; available++) {
        int ret = sdiohal_rx_buf_init();
        assert(ret == (available < SDIOHAL_RX_NODE_NUM ? -ENOMEM : 0));
        assert(state.list_rx_buf.node_num == available);
        sdiohal_rx_buf_deinit();
        assert(!allocated && !state.list_rx_buf.node_num);
        assert(!state.list_rx_buf.mbuf_head && !state.list_rx_buf.mbuf_tail);
    }
    state.frag_ctl.frag.page = &state;
    state.frag_ctl.pagecnt_bias = 2;
    sdiohal_rx_buf_deinit();
    assert(drained == 1);
    return 0;
}
'''
        execute(code)

    def test_sdio_parser_skips_unknown_channels_and_bounds_the_actual_buffer(self):
        code = r'''
#include <assert.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#define SDIOHAL_ALIGN_4BYTE(n) (((n)+3)&~3)
#define SDIO_PUB_HEADER_SIZE 4
#define SDIO_CHANNEL_NUM 32
#define MAX_PAC_SIZE 2048
struct sdio_puh_t { unsigned int pad:6,check_sum:1,len:16,eof:1,subtype:4,type:4; };
struct mbuf_t { unsigned char *buf; int len; struct mbuf_t *next; };
struct sdiohal_list_t { struct mbuf_t *mbuf_head,*mbuf_tail;int node_num; };
struct sdiohal_data_t {
    int rx_packer_cnt, rx_spinlock;
    struct sdiohal_list_t list_rx_buf;
    struct { int pagecnt_bias; } frag_ctl;
};
static struct sdiohal_data_t state;
static struct sdiohal_data_t *sdiohal_get_data(void) { return &state; }
static void spin_lock_bh(int *lock) { assert(!(*lock)++); }
static void spin_unlock_bh(int *lock) { assert((*lock)-- == 1); }
static int sdiohal_hwtype_to_channel(int dir,int type,int subtype) {
    (void)dir;(void)subtype;return type==1?3:32;
}
static void sdiohal_data_list_assignment(struct mbuf_t *m,struct sdio_puh_t *p,int ch) {
    assert(m->len==4 && m->buf==(unsigned char *)p && ch==3 && !m->next);
}
'''
        common = (DRIVER / 'unisocwcn/sdio/sdiohal_common.c').read_text()
        code += function(common, 'sdiohal_get_rx_mbuf_node') + '\n'
        code += function((DRIVER / 'unisocwcn/sdio/sdiohal_rx.c').read_text(), 'sdiohal_rx_buf_parser')
        code += r'''
int main(void) {
    unsigned int words[4]={0};
    struct sdio_puh_t *unknown=(void *)words,*good=(void *)(words+2);
    struct mbuf_t nodes[2] = {0};
    nodes[0].next = &nodes[1];
    state.list_rx_buf = (struct sdiohal_list_t){&nodes[0], &nodes[1], 2};
    unknown->type=2;unknown->len=4;good->type=1;good->len=4;
    assert(!sdiohal_rx_buf_parser((char *)words,8,sizeof(words)) && state.rx_packer_cnt==1);
    assert(state.list_rx_buf.mbuf_head == &nodes[1] && state.list_rx_buf.node_num == 1);
    unknown->len=0;assert(sdiohal_rx_buf_parser((char *)words,4,sizeof(words))==-EINVAL);
    unknown->len=4;assert(sdiohal_rx_buf_parser((char *)words,8,3)==-EINVAL);
    assert(sdiohal_rx_buf_parser((char *)words,8,7)==-EINVAL);
    assert(sdiohal_rx_buf_parser((char *)words,1000,sizeof(words))==-EINVAL);
    assert(!state.list_rx_buf.mbuf_head && !state.list_rx_buf.mbuf_tail);
    assert(sdiohal_rx_buf_parser((char *)words,8,sizeof(words)) == -ENOBUFS);
    assert(!state.rx_spinlock && state.frag_ctl.pagecnt_bias == -2);
    assert(state.rx_packer_cnt==2);return 0;
}
'''
        execute(code)
