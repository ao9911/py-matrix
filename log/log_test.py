from . import log


def setup_module():
    log.init(log.Config(app_name="test", debug=False))


def test_debug():
    log.debug("hello debug")
    log.debugf("hello number=%d", 100)


def test_info():
    log.info("hello")
    log.infof("hello number=%d", 100)


def test_warn():
    log.warn("hello")
    log.warnf("hello number=%d", 100)


def test_error():
    log.error("hello")
    log.errorf("hello number=%d", 100)


def test_ctx_info():
    log.ctx_info("abc-123", "hello world")
