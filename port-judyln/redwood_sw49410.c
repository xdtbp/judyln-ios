/*
 * The touch screen of the LG G7 (judyln, SDM845): a SiliconWorks SW49410 on the SPI bus of the
 * SoC's serial engine 5 (QUP5), as a source of touches for /dev/redwood-touch (sys/redwood_input.h).
 * Only with boot-arg touchscreen=1.
 *
 * There is no clock, pin or SPI framework in this kernel, so the driver does all of it itself,
 * in the order the vendor's Linux driver does: clocks (GCC wrap0 SE5), pins (TLMM), the SPI engine
 * (GENI in FIFO mode, polled), then the chip (reset, an 8-write init sequence, and reads of the
 * touch report whenever the interrupt line goes low).
 *
 * Protocol from Linux mainline drivers/input/touchscreen/sw49410-ts-spi.c (Paul Sajna, 2025):
 *   read:  TX[0] = 0x20 | ((addr >> 8) & 0x0f), TX[1] = addr & 0xff; RX = 6 header bytes + data
 *   write: TX[0] = 0x40 | ((addr >> 8) & 0x0f), TX[1] = addr & 0xff, then the data
 *   TC_IC_STATUS = 0x200; a report is 132 bytes after the 6-byte RX header.
 *
 * Addresses: the phone's device tree (spi@894000, pinctrl@3400000, gcc@100000), Linux
 * drivers/clk/qcom/gcc-sdm845.c (gcc_qupv3_wrap0_s5_clk), drivers/pinctrl/qcom/pinctrl-sdm845.c,
 * drivers/soc/qcom/qcom-geni-se.c, and bsd/dev/redwood_goodix.c for the GENI SPI in FIFO mode.
 */
#include <kern/clock.h>
#include <kern/thread.h>
#include <libkern/libkern.h>
#include <mach/mach_types.h>
#include <pexpert/pexpert.h>
#include <sys/redwood_input.h>
#include <sys/systm.h>

extern vm_offset_t ml_io_map(vm_offset_t phys_addr, vm_size_t size);

/* 直接写进 loader 的日志缓冲（loader_return.c），loader 的 kdump 能读到。
 * 这里不用 printf：console 在 bsd_init 阶段还没接上 loader_log，printf 会进 msgbuf、
 * 正常运行时 loader 读不到（只有 panic 时才 dump msgbuf）。 */
extern void loader_log_line(const char *line);

static void
sw49410_log(const char *fmt, ...)
{
	char buf[256];
	va_list ap;

	va_start(ap, fmt);
	(void)vsnprintf(buf, sizeof(buf), fmt, ap);
	va_end(ap);
	loader_log_line(buf);
}

/* ---- the phone's own addresses (judyln, SDM845) ---- */
#define GCC_PHYS                0x00100000UL
#define TLMM_PHYS               0x03400000UL
#define SE_PHYS                 0x00894000UL    /* QUP5 / spi@894000 */

/* TLMM tiles (pinctrl-sdm845.c): EAST = 0x00100000, NORTH = 0x00500000, SOUTH = 0x00900000 */
#define TLMM_EAST               0x00100000UL    /* gpio 85..88 (SPI qup5) */
#define TLMM_NORTH              0x00500000UL    /* gpio 31 (irq), 32 (reset) */
#define TLMM_PIN_STRIDE         0x1000UL

/* pin function "qup5": on gpio85..88 it is funcs[1] (PINGROUP(85, EAST, qup5, ...)) so mux = 1 */
#define CFG_QUP5_8MA            0x0C4           /* function 1, drive 8 mA (3<<6), no pull */

/* GCC clock votes for QUP wrap0 (gcc-sdm845.c gcc_qupv3_wrap0_s5_clk) */
#define GCC_VOTE_APPS           0x5200c
#define VOTE_WRAP0_M_AHB        (1u << 6)
#define VOTE_WRAP0_S_AHB        (1u << 7)
#define VOTE_WRAP0_S5           (1u << 15)
#define GCC_WRAP0_M_AHB_CBCR    0x17004
#define GCC_WRAP0_S_AHB_CBCR    0x17008
#define GCC_WRAP0_S5_CBCR       0x17620
#define GCC_WRAP0_S5_RCG        0x17624         /* CMD; CFG at +4 */
#define CBCR_OFF                (1u << 31)

/* GENI serial engine registers (qcom-geni-se.c; the SPI in FIFO mode, polled) */
#define GENI_FW_REVISION_RO     (se + 0x068)
#define GENI_IF_DISABLE_RO      (se + 0x064)
/* 可写控制：清 bit0 重新启用 FIFO 接口（Linux geni_load_se_fw 用 SE_FIFO_IF_DISABLE）。 */
#define SE_DMA_IF_EN            (se + 0x2004)   /* bit0: DMA interface enable */
#define GENI_FIFO_IF_DISABLE    (se + 0x2008)   /* bit0: FIFO interface disable */
#define SE_HW_PARAM_0           (se + 0xe24)
#define GENI_CGC_CTRL           (se + 0x028)
#define GENI_OUTPUT_CTRL        (se + 0x024)
#define GENI_FORCE_DEFAULT      (se + 0x020)
#define GENI_SER_M_CLK_CFG      (se + 0x048)
#define GENI_CLK_SEL            (se + 0x07c)
#define GENI_STATUS             (se + 0x040)
#define GENI_M_CMD0             (se + 0x600)
#define GENI_M_CMD_CTRL         (se + 0x604)
#define GENI_M_IRQ_STATUS       (se + 0x610)
#define GENI_M_IRQ_EN           (se + 0x614)
#define GENI_M_IRQ_CLEAR        (se + 0x618)
#define GENI_TX_FIFO            (se + 0x700)
#define GENI_RX_FIFO            (se + 0x780)
#define GENI_TX_FIFO_STATUS     (se + 0x800)
#define GENI_RX_FIFO_STATUS     (se + 0x804)
#define GENI_TX_WATERMARK       (se + 0x80c)
#define GENI_RX_WATERMARK       (se + 0x810)
#define GENI_RX_RFR_WATERMARK   (se + 0x814)
#define GENI_DMA_MODE_EN        (se + 0x258)
#define SE_IRQ_EN               (se + 0xe1c)
#define SE_GSI_EVENT_EN         (se + 0xe18)
#define SE_DMA_TX_IRQ_CLR       (se + 0xc44)
#define SE_DMA_RX_IRQ_CLR       (se + 0xd44)
#define SE_DMA_GENERAL_CFG      (se + 0xe30)
#define GENI_TX_PACKING_CFG0    (se + 0x260)
#define GENI_TX_PACKING_CFG1    (se + 0x264)
#define GENI_RX_PACKING_CFG0    (se + 0x284)
#define GENI_RX_PACKING_CFG1    (se + 0x288)
#define GENI_BYTE_GRAN          (se + 0x254)
#define SPI_TRANS_CFG           (se + 0x25c)
#define SPI_WORD_LEN            (se + 0x268)
#define SPI_CPHA                (se + 0x224)
#define SPI_CPOL                (se + 0x230)
#define SPI_LOOPBACK            (se + 0x22c)
#define SPI_DEMUX_SEL           (se + 0x250)
#define SPI_DEMUX_OUTPUT_INV    (se + 0x24c)
#define SPI_DELAY_COUNTERS      (se + 0x278)
#define SPI_TX_TRANS_LEN        (se + 0x26c)
#define SPI_RX_TRANS_LEN        (se + 0x270)

#define M_CMD_DONE              (1u << 0)
#define M_CMD_CANCEL            (1u << 2)
#define M_CMD_ABORT             (1u << 3)
#define M_ERRORS                (0x7fc00000u)   /* the error bits between the low statuses and M_CMD_DONE */
#define SPI_FULL_DUPLEX         (0x00u << 27)   /* operation 0 = full duplex */

/* SW49410 protocol (sw49410-ts-spi.c) */
#define SW49410_PACKET_SIZE     132
#define SW49410_MAX_FINGER      10
#define SW49410_MAX_X           1439
#define SW49410_MAX_Y           3119
#define SPI_BUS_RX_HDR_SZ       6
#define SPI_BUS_TX_HDR_SZ       2
#define TC_IC_STATUS            0x200

#define TOUCHSTS_IDLE           0
#define TOUCHSTS_DOWN           1
#define TOUCHSTS_MOVE           2
#define TOUCHSTS_UP             3

/* touch gpio pins */
#define GPIO_IRQ                31
#define GPIO_RESET              32

/* SPI pins (Open-Q 845 hardware manual): gpio85=MISO, gpio86=MOSI, gpio87=CLK, gpio88=CS */
#define PIN_SPI_MISO            85
#define PIN_SPI_MOSI            86
#define PIN_SPI_CLK             87
#define PIN_SPI_CS              88

static vm_offset_t tlmm, gcc, se;
static uint32_t fifo_depth;
static uint32_t se_source_hz = 19200000;

static inline uint32_t
rd(vm_offset_t a)
{
	return *(volatile uint32_t *)a;
}

static inline void
wr(vm_offset_t a, uint32_t v)
{
	*(volatile uint32_t *)a = v;
}

static void
sleep_us(uint32_t us)
{
	delay_for_interval(us, NSEC_PER_USEC);
}

static void
sleep_ms(uint32_t ms)
{
	delay_for_interval(ms, NSEC_PER_MSEC);
}

/* pin register base: control at +0, IO (level) at +4 */
static vm_offset_t
pin_base(uint32_t pin, uint32_t tile)
{
	return tlmm + tile + TLMM_PIN_STRIDE * pin;
}

/* ---- clocks: GCC wrap0 SE5 (the serial engine's three clocks) ---- */
static int
clocks_on(void)
{
	uint32_t cfg;

	/* the RCG (crystal, divider 1) */
	cfg = rd(gcc + GCC_WRAP0_S5_RCG + 4);
	wr(gcc + GCC_WRAP0_S5_RCG + 4, (cfg & ~0x371fu) | 1);
	wr(gcc + GCC_WRAP0_S5_RCG, rd(gcc + GCC_WRAP0_S5_RCG) | 1);
	for (int i = 0; i < 500 && (rd(gcc + GCC_WRAP0_S5_RCG) & 1); i++) {
		sleep_us(100);
	}
	if (rd(gcc + GCC_WRAP0_S5_RCG) & 1) {
		sw49410_log("sw49410: the serial engine's clock does not take its configuration (%#x)\n",
		    rd(gcc + GCC_WRAP0_S5_RCG));
	}

	/* the three votes: master AHB, slave AHB, the engine */
	wr(gcc + GCC_VOTE_APPS, rd(gcc + GCC_VOTE_APPS) | VOTE_WRAP0_M_AHB | VOTE_WRAP0_S_AHB | VOTE_WRAP0_S5);
	for (int i = 0; i < 1000 && ((rd(gcc + GCC_WRAP0_M_AHB_CBCR) | rd(gcc + GCC_WRAP0_S_AHB_CBCR) |
	    rd(gcc + GCC_WRAP0_S5_CBCR)) & CBCR_OFF); i++) {
		sleep_us(100);
	}
	if ((rd(gcc + GCC_WRAP0_M_AHB_CBCR) | rd(gcc + GCC_WRAP0_S_AHB_CBCR) | rd(gcc + GCC_WRAP0_S5_CBCR)) & CBCR_OFF) {
		sw49410_log("sw49410: clocks stay off: %#x %#x %#x\n", rd(gcc + GCC_WRAP0_M_AHB_CBCR),
		    rd(gcc + GCC_WRAP0_S_AHB_CBCR), rd(gcc + GCC_WRAP0_S5_CBCR));
		return 0;
	}
	return 1;
}

/* ---- pins ---- */
static void
pins_setup(void)
{
	/* the four SPI pins to the engine's function (mux 1 = "qup5" on gpio85..88), 8 mA, no pull */
	for (uint32_t pin = 85; pin <= 88; pin++) {
		vm_offset_t b = pin_base(pin, TLMM_EAST);
		uint32_t cfg = rd(b);

		cfg = (cfg & ~(0x3u | (0xFu << 2) | (0x7u << 6))) | (1u << 2) | (3u << 6) | 0x0;
		wr(b, cfg);
	}
	/* the interrupt pin: input, no pull */
	{
		vm_offset_t b = pin_base(GPIO_IRQ, TLMM_NORTH);
		uint32_t cfg = rd(b);

		cfg = (cfg & ~((0x3u) | (0xFu << 2) | (0x7u << 6) | (1u << 9))) | (0u << 2);
		wr(b, cfg);
	}
	/* the reset pin: output, driven */
	{
		vm_offset_t b = pin_base(GPIO_RESET, TLMM_NORTH);
		uint32_t cfg = rd(b);

		cfg = (cfg & ~((0x3u) | (0xFu << 2) | (0x7u << 6) | (1u << 9))) | (0u << 2) | (1u << 9);
		wr(b, cfg);
	}
}

static int
gpio_out(uint32_t pin, uint32_t tile, int level)
{
	vm_offset_t b = pin_base(pin, tile);

	wr(b + 4, (rd(b + 4) & ~2u) | (level ? 2u : 0u));
	return 0;
}

static int
gpio_in(uint32_t pin, uint32_t tile)
{
	vm_offset_t b = pin_base(pin, tile);

	return (rd(b + 4) & 1) != 0;
}

/* config 字：[1:0] pull, [5:2] function, [8:6] drive(mA/2-1), [9] output */
static void
gpio_config(uint32_t pin, uint32_t tile, uint32_t function, uint32_t pull, uint32_t ma, int output)
{
	vm_offset_t b = pin_base(pin, tile);
	uint32_t cfg = pull | (function << 2) | ((ma / 2 - 1) << 6) | (output ? (1u << 9) : 0);

	wr(b, cfg);
}

/* ---- SPI by hand (when the serial engine's FIFO interface is disabled) ---- */
static bool
bitbang_transfer(const uint8_t *tx, uint8_t *rx, uint32_t length)
{
	gpio_out(PIN_SPI_CS, TLMM_EAST, 0);
	for (uint32_t i = 0; i < length; i++) {
		uint8_t out = tx ? tx[i] : 0, in = 0;

		for (int bit = 7; bit >= 0; bit--) {
			gpio_out(PIN_SPI_MOSI, TLMM_EAST, (out >> bit) & 1);
			gpio_out(PIN_SPI_CLK, TLMM_EAST, 1);
			in = (uint8_t)(in << 1 | gpio_in(PIN_SPI_MISO, TLMM_EAST));
			gpio_out(PIN_SPI_CLK, TLMM_EAST, 0);
		}
		if (rx) {
			rx[i] = in;
		}
	}
	gpio_out(PIN_SPI_CS, TLMM_EAST, 1);
	return true;
}

static void
bitbang_init(void)
{
	/* 先把电平放好，再切方向，避免误驱动 */
	gpio_out(PIN_SPI_CS, TLMM_EAST, 1);
	gpio_out(PIN_SPI_CLK, TLMM_EAST, 0);
	gpio_out(PIN_SPI_MOSI, TLMM_EAST, 0);
	gpio_config(PIN_SPI_CS, TLMM_EAST, 0, 0, 6, 1);
	gpio_config(PIN_SPI_CLK, TLMM_EAST, 0, 0, 6, 1);
	gpio_config(PIN_SPI_MOSI, TLMM_EAST, 0, 0, 6, 1);
	gpio_config(PIN_SPI_MISO, TLMM_EAST, 0, 0, 2, 0);
}

/* the transfer in use: the GENI FIFO, or the pins by hand (set in sw49410_thread) */
static bool (*spi_transfer)(const uint8_t *tx, uint8_t *rx, uint32_t length);

/* ---- the GENI SPI engine ---- */
static const char *
geni_spi_init(uint32_t hz)
{
	uint32_t divider;

	if ((rd(GENI_FW_REVISION_RO) >> 8 & 0xff) != 1) {
		return "the serial engine has no SPI firmware";
	}
	/* boot firmware 会把 FIFO 接口禁用（GENI_IF_DISABLE_RO bit0，小米8 的 EXP-0068）。
	 * sdm845 没有可写的 SE_FIFO_IF_DISABLE(0x2008) 寄存器（写它直接挂死），
	 * FORCE_DEFAULT 也清不掉这个位。禁用就退回 bit-bang，不在这里硬试。 */
	if (rd(GENI_IF_DISABLE_RO) & 1) {
		return "the serial engine's FIFO interface is disabled";
	}
	fifo_depth = rd(SE_HW_PARAM_0) >> 16 & 0x3f;
	if (fifo_depth < 4) {
		return "the serial engine reports no FIFO";
	}
	wr(SE_GSI_EVENT_EN, 0);
	wr(GENI_M_IRQ_CLEAR, 0xffffffff);
	wr(SE_DMA_TX_IRQ_CLR, 0xffffffff);
	wr(SE_DMA_RX_IRQ_CLR, 0xffffffff);
	wr(GENI_CGC_CTRL, rd(GENI_CGC_CTRL) | 0x7f);
	wr(SE_DMA_GENERAL_CFG, rd(SE_DMA_GENERAL_CFG) | 0xf);
	wr(GENI_OUTPUT_CTRL, 0x7f);
	wr(GENI_FORCE_DEFAULT, 1);
	wr(GENI_DMA_MODE_EN, rd(GENI_DMA_MODE_EN) & ~1u);
	wr(GENI_RX_WATERMARK, fifo_depth - 3);
	wr(GENI_RX_RFR_WATERMARK, fifo_depth - 2);
	wr(GENI_TX_WATERMARK, 0);
	wr(SE_IRQ_EN, rd(SE_IRQ_EN) | 0xf);
	wr(GENI_M_IRQ_EN, rd(GENI_M_IRQ_EN) | 0x7fc0007f);

	wr(SPI_LOOPBACK, 0);
	wr(SPI_DEMUX_SEL, 0);
	wr(SPI_CPHA, 0);
	wr(SPI_CPOL, 0);
	wr(SPI_DEMUX_OUTPUT_INV, 0);
	wr(SPI_TRANS_CFG, rd(SPI_TRANS_CFG) & ~2u);
	wr(SPI_DELAY_COUNTERS, 0);
	wr(GENI_TX_PACKING_CFG0, 0x0007f8fe);
	wr(GENI_TX_PACKING_CFG1, 0x000ffefe);
	wr(GENI_RX_PACKING_CFG0, 0x0007f8fe);
	wr(GENI_RX_PACKING_CFG1, 0x000ffefe);
	wr(GENI_BYTE_GRAN, 0);
	wr(SPI_WORD_LEN, 8 - 4);

	divider = (se_source_hz + hz - 1) / hz;
	wr(GENI_CLK_SEL, 0);
	wr(GENI_SER_M_CLK_CFG, (divider ? divider : 1) << 4 | 1);
	return NULL;
}

static void
geni_drain(uint8_t *rx, uint32_t length, uint32_t *received)
{
	uint32_t status = rd(GENI_RX_FIFO_STATUS), words = status & 0x01ffffff, bytes = words * 4;

	if (status & 0x80000000u) {
		uint32_t valid = status >> 28 & 7;

		if (valid && valid < 4) {
			bytes -= 4 - valid;
		}
	}
	for (uint32_t i = 0; i < words; i++) {
		uint32_t word = rd(GENI_RX_FIFO);

		for (int j = 0; j < 4 && bytes; j++, bytes--) {
			if (*received < length) {
				if (rx) {
					rx[*received] = (uint8_t)(word >> (8 * j));
				}
				(*received)++;
			}
		}
	}
}

static void
geni_recover(void)
{
	wr(GENI_M_CMD_CTRL, 1u << 2);
	for (int i = 0; i < 2000 && !(rd(GENI_M_IRQ_STATUS) & M_CMD_CANCEL); i++) {
		sleep_us(100);
	}
	if (!(rd(GENI_M_IRQ_STATUS) & M_CMD_CANCEL)) {
		wr(GENI_M_CMD_CTRL, 1u << 1);
		for (int i = 0; i < 2000 && !(rd(GENI_M_IRQ_STATUS) & M_CMD_ABORT); i++) {
			sleep_us(100);
		}
	}
	for (int i = 0; i < 64 && (rd(GENI_RX_FIFO_STATUS) & 0x01ffffff); i++) {
		(void)rd(GENI_RX_FIFO);
	}
	wr(GENI_M_IRQ_CLEAR, 0xffffffff);
}

/* one full-duplex transfer: `length` bytes out (zeros without tx) and as many in */
static bool
geni_transfer(const uint8_t *tx, uint8_t *rx, uint32_t length)
{
	uint32_t sent = 0, received = 0, status = 0;

	for (int i = 0; rd(GENI_STATUS) & 1; i++) {
		if (i > 2000) {
			geni_recover();
			break;
		}
		sleep_us(100);
	}
	wr(GENI_M_IRQ_CLEAR, 0xffffffff);
	wr(SPI_TX_TRANS_LEN, length);
	wr(SPI_RX_TRANS_LEN, length);
	wr(GENI_M_CMD0, SPI_FULL_DUPLEX);
	for (int deadline = 0; deadline < 20000; deadline++) {
		while (sent < length && (rd(GENI_TX_FIFO_STATUS) & 0x0fffffff) + 1 < fifo_depth) {
			uint32_t word = 0;

			for (int j = 0; j < 4 && sent < length; j++, sent++) {
				word |= (uint32_t)(tx ? tx[sent] : 0) << (8 * j);
			}
			wr(GENI_TX_FIFO, word);
		}
		status = rd(GENI_M_IRQ_STATUS);
		geni_drain(rx, length, &received);
		if (status & M_ERRORS) {
			break;
		}
		if (status & M_CMD_DONE) {
			geni_drain(rx, length, &received);
			wr(GENI_M_IRQ_CLEAR, status);
			if (received == length) {
				return true;
			}
			return false;
		}
		sleep_us(100);
	}
	return false;
}

/* SW49410 register read / write over the engine */
static bool
sw49410_read(uint16_t addr, uint8_t *data, uint32_t size)
{
	/* geni_transfer 会按 length(=6+size) 读 tx[0..length-1]，tx 必须够长（Linux 原版是全零大缓冲） */
	uint8_t tx[SPI_BUS_RX_HDR_SZ + SW49410_PACKET_SIZE];

	memset(tx, 0, sizeof(tx));
	tx[0] = 0x20 | ((addr >> 8) & 0x0f);
	tx[1] = (uint8_t)(addr & 0xff);
	return spi_transfer(tx, data, SPI_BUS_RX_HDR_SZ + size);
}

static bool
sw49410_write(uint16_t addr, const uint8_t *data, uint32_t size)
{
	uint8_t tx[SW49410_PACKET_SIZE + 2];

	tx[0] = 0x40 | ((addr >> 8) & 0x0f);
	tx[1] = (uint8_t)(addr & 0xff);
	memcpy(&tx[2], data, size);
	return spi_transfer(tx, NULL, SPI_BUS_TX_HDR_SZ + size);
}

/* the chip's init sequence, eight 6-byte writes (sw49410-ts-spi.c init_sequence) */
static const uint8_t init_sequence[8][6] = {
	{ 0x6f, 0xe4, 0x01, 0x00, 0x00, 0x00 },
	{ 0x6f, 0xe5, 0x00, 0x00, 0x00, 0x00 },
	{ 0x6f, 0xf3, 0x03, 0x00, 0x00, 0x00 },
	{ 0x6f, 0xf3, 0x03, 0x00, 0x00, 0x00 },
	{ 0x6f, 0xf3, 0x03, 0x00, 0x00, 0x00 },
	{ 0x6c, 0x00, 0x01, 0x00, 0x00, 0x00 },
	{ 0x6c, 0x01, 0x01, 0x00, 0x00, 0x00 },
	{ 0x6c, 0x03, 0x85, 0x01, 0x00, 0x00 },
};

/* the chip: reset pin is active-low (GPIO_ACTIVE_LOW), so the physical sequence must
 * end released (high).  Linux (sw49410-ts-spi.c) does gpiod_set_value(false), then true,
 * then false -- which for an active-low line is physical high, low, high: release, assert
 * reset, release.  Ending low holds the chip in reset: it never reports touches. */
static void
sw49410_reset(void)
{
	gpio_out(GPIO_RESET, TLMM_NORTH, 1);   /* released (high) */
	sleep_ms(90);
	gpio_out(GPIO_RESET, TLMM_NORTH, 0);   /* assert reset (low) */
	sleep_ms(90);
	gpio_out(GPIO_RESET, TLMM_NORTH, 1);   /* released (high) */
	sleep_ms(90);
}

static void
sw49410_init_chip(void)
{
	for (int i = 0; i < 8; i++) {
		if (!spi_transfer(init_sequence[i], NULL, 6)) {
			sw49410_log("sw49410: init sequence write %d failed\n", i);
		}
		sleep_ms(100);
	}
}

/* the touch report: read 0x200, then the data after the 6-byte RX header */
struct sw49410_touch_data {
	uint8_t tool_event;             /* little-endian bitfields: tool_type:4 (bit3:0), event:4 (bit7:4) */
	uint8_t track_id;
	uint16_t x;
	uint16_t y;
	uint8_t pressure;
	uint8_t angle;
	uint16_t width_major;
	uint16_t width_minor;
} __attribute__((packed));

struct sw49410_touch_info {
	uint32_t ic_status;
	uint32_t device_status;
	uint32_t flags;                 /* wakeup_type:8(bit7:0), touch_cnt:5(bit12:8), button_cnt:3(bit15:13), palm_bit:16(bit31:16) */
	struct sw49410_touch_data data[SW49410_MAX_FINGER];
} __attribute__((packed));

static void
process_touch(const uint8_t *rx_buf)
{
	const struct sw49410_touch_info *ti = (const void *)(rx_buf + SPI_BUS_RX_HDR_SZ);
	uint32_t touch_cnt = (ti->flags >> 8) & 0x1f;

	for (uint32_t i = 0; i < touch_cnt && i < SW49410_MAX_FINGER; i++) {
		const struct sw49410_touch_data *d = &ti->data[i];
		uint32_t event = (d->tool_event >> 4) & 0x0f;
		uint32_t type = 0;

		if (event == TOUCHSTS_DOWN) {
			type = REDWOOD_TOUCH_DOWN;
		} else if (event == TOUCHSTS_MOVE) {
			type = REDWOOD_TOUCH_MOVE;
		} else if (event == TOUCHSTS_UP) {
			type = REDWOOD_TOUCH_UP;
		} else {
			continue;
		}
		redwood_touch_post(type, d->track_id,
		    (uint32_t)d->x * 65535u / SW49410_MAX_X,
		    (uint32_t)d->y * 65535u / SW49410_MAX_Y);
	}
}

/* the polling loop: when the interrupt line is low, read the report */
static void
touch_poll(void)
{
	uint8_t rx_buf[SW49410_PACKET_SIZE + SPI_BUS_RX_HDR_SZ];
	uint32_t irq_seen = 0, read_ok = 0, poll = 0;

	for (;;) {
		int triggered = !gpio_in(GPIO_IRQ, TLMM_NORTH);

		/* GPIO 中断可能是边沿脉冲，8ms 轮询会错过；每 100 次循环(800ms)主动读一次兜底 */
		if (triggered || (++poll % 100) == 0) {
			if (triggered) {
				irq_seen++;
			}
			memset(rx_buf, 0, sizeof(rx_buf));
			if (sw49410_read(TC_IC_STATUS, rx_buf, SW49410_PACKET_SIZE)) {
				read_ok++;
				if (read_ok <= 5 || read_ok % 100 == 0) {
					const struct sw49410_touch_info *ti = (const void *)(rx_buf + SPI_BUS_RX_HDR_SZ);
					uint32_t cnt = (ti->flags >> 8) & 0x1f;

					sw49410_log("sw49410: %s irq#%u read#%u cnt=%u ic=%x fl=%x te=%02x x=%u y=%u\n",
					    triggered ? "irq" : "poll", irq_seen, read_ok, cnt, ti->ic_status, ti->flags,
					    (uint32_t)ti->data[0].tool_event,
					    (uint32_t)ti->data[0].x, (uint32_t)ti->data[0].y);
				}
				process_touch(rx_buf);
			}
		}
		sleep_us(8000);         /* 125 times a second */
	}
}

static void
sw49410_thread(__unused void *parameter, __unused wait_result_t result)
{
	const char *why;

	/*
	 * TLMM 的 tile 是分散的：gpio85..88 在 EAST(0x00100000)、gpio31/32 在
	 * NORTH(0x00500000)、更高编号还有更远的 tile。之前只映射 2MB，访问 NORTH
	 * tile 直接 translation fault（far=0xfffffff06451f000 正是 pin_base(31,
	 * NORTH)）。映射 16MB 覆盖所有 tile 一劳永逸。
	 */
	tlmm = ml_io_map(TLMM_PHYS, 0x1000000);
	gcc = ml_io_map(GCC_PHYS, 0x200000);
	se = ml_io_map(SE_PHYS, 0x4000);

	if (!clocks_on()) {
		sw49410_log("sw49410: clocks did not come on\n");
		return;
	}
	pins_setup();
	why = geni_spi_init(50000000);  /* spi-max-frequency */
	if (why != NULL) {
		/* FIFO 接口被 boot firmware 禁用（sdm845 无 0x2008 可写寄存器，重启用不了）：
		 * 退回 GPIO 手动 bit-bang SPI（goodix.c 的做法）。 */
		sw49410_log("sw49410: %s; driving the SPI pins by hand\n", why);
		bitbang_init();
		spi_transfer = bitbang_transfer;
	} else {
		spi_transfer = geni_transfer;
	}
	sw49410_reset();
	sw49410_init_chip();
	sw49410_log("sw49410: touch screen up (irq gpio %u, reset gpio %u, %s)\n",
	    GPIO_IRQ, GPIO_RESET, spi_transfer == bitbang_transfer ? "bit-bang" : "FIFO");

	touch_poll();                   /* never returns */
}

void
redwood_sw49410_init(void)
{
	uint32_t enabled = 0;
	thread_t thread;

	if (!PE_parse_boot_argn("sw49410", &enabled, sizeof(enabled)) || !enabled) {
		return;
	}
	if (kernel_thread_start(sw49410_thread, NULL, &thread) == KERN_SUCCESS) {
		thread_deallocate(thread);
	}
}
