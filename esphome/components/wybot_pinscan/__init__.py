import esphome.codegen as cg
import esphome.config_validation as cv
from esphome.const import CONF_ID

wybot_pinscan_ns = cg.esphome_ns.namespace("wybot_pinscan")
WybotPinScan = wybot_pinscan_ns.class_("WybotPinScan", cg.Component)

CONF_UART_NUM = "uart_num"
CONF_CANDIDATE_PINS = "candidate_pins"
CONF_BAUDS = "bauds"
CONF_DWELL_MS = "dwell_ms"
CONF_ACTIVE = "active"
CONF_TX_CANDIDATES = "tx_candidates"
CONF_PROBE = "probe"
CONF_HOLD_HIGH = "hold_high"
CONF_HOLD_LOW = "hold_low"

# Explicit allow-list so a typo can never name an in-package flash pin (11-17).
# Permitted: general GPIOs 0-10 (incl. strapping 2/8/9 -- passive input-enable at runtime is
# harmless), 18/19 (native USB D-/D+; routable to a UART when no USB host is attached, which is the
# case on the sealed robot -- needed because the robot may wire the GD32 link there), and 20/21.
_SAFE_PINS = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 18, 19, 20, 21]


def _safe_pin(value):
    v = cv.int_(value)
    if v not in _SAFE_PINS:
        raise cv.Invalid(
            f"GPIO{v} is not probe-safe (flash 11-17 / USB-JTAG 18-19 are excluded); "
            f"allowed: {_SAFE_PINS}"
        )
    return v


CONFIG_SCHEMA = cv.Schema(
    {
        cv.GenerateID(): cv.declare_id(WybotPinScan),
        # UART1 by default: UART0/USB-CDC is the console on the C3.
        cv.Optional(CONF_UART_NUM, default=1): cv.int_range(min=0, max=1),
        # First pass: GPIOs most plausibly wired to the GD32. Add 20/21 (2nd pass) and 2/8/9
        # (3rd pass) via the yaml if the first pass finds nothing.
        cv.Optional(CONF_CANDIDATE_PINS, default=[0, 1, 3, 4, 5, 6, 7, 10]): cv.ensure_list(
            _safe_pin
        ),
        # 9600 is the Tuya default; MCUs may only answer when polled, so dwell long.
        cv.Optional(CONF_BAUDS, default=[115200, 9600]): cv.ensure_list(cv.positive_int),
        cv.Optional(CONF_DWELL_MS, default=20000): cv.positive_int,
        # ACTIVE mode: drive a probe out each TX candidate while listening on each RX candidate.
        # Use when the MCU is a slave that never transmits unsolicited (e.g. the robot GD32).
        cv.Optional(CONF_ACTIVE, default=False): cv.boolean,
        cv.Optional(CONF_TX_CANDIDATES): cv.ensure_list(_safe_pin),
        # Default probe (set in C++) is the 0x01[01] product-info query the GD32 answers.
        cv.Optional(CONF_PROBE): cv.ensure_list(cv.hex_uint8_t),
        # ENABLE test: pins held statically high/low for the whole scan (excluded from the sweep).
        cv.Optional(CONF_HOLD_HIGH): cv.ensure_list(_safe_pin),
        cv.Optional(CONF_HOLD_LOW): cv.ensure_list(_safe_pin),
    }
).extend(cv.COMPONENT_SCHEMA)


async def to_code(config):
    var = cg.new_Pvariable(config[CONF_ID])
    await cg.register_component(var, config)
    cg.add(var.set_uart_num(config[CONF_UART_NUM]))
    cg.add(var.set_pins(config[CONF_CANDIDATE_PINS]))
    cg.add(var.set_bauds(config[CONF_BAUDS]))
    cg.add(var.set_dwell_ms(config[CONF_DWELL_MS]))
    cg.add(var.set_active(config[CONF_ACTIVE]))
    if CONF_TX_CANDIDATES in config:
        cg.add(var.set_tx_candidates(config[CONF_TX_CANDIDATES]))
    if CONF_PROBE in config:
        cg.add(var.set_probe(config[CONF_PROBE]))
    if CONF_HOLD_HIGH in config:
        cg.add(var.set_hold_high(config[CONF_HOLD_HIGH]))
    if CONF_HOLD_LOW in config:
        cg.add(var.set_hold_low(config[CONF_HOLD_LOW]))
