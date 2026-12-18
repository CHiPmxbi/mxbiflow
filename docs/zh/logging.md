# 日志

导入 mxbiflow 不会配置日志。如果想直接使用一套现成的配置，需要启用可选的 `log` extra，调用一次 `setup_logging()`，然后直接使用 loguru：

```shell
uv add "mxbiflow[log] @ git+https://github.com/CHiPmxbi/mxbiflow.git@<commit>"
```

```python
from loguru import logger
from mxbiflow.utils.logger import setup_logging

setup_logging(level="DEBUG", log_file="log/mxbi.log")

logger.info("session started: {}", session_id)
```

`setup_logging()` 把 mxbiflow 的日志转到 loguru，并配置输出位置：stderr，以及一个可选的日志文件，它会自动轮转，内容是 JSON。loguru 的 logger 是全局唯一的，所以上面导入的 `logger` 就是配置好的那一个，函数不需要返回它。命令行 `python -m mxbiflow` 会自动启用这套配置。

## RFID 日志

RFID 标签、错误和身份变化还会写入单独的 `rfid.log`。它和主日志在同一个目录，轮转和保留的设置也相同。`rfid_log_file="log/custom-rfid.log"` 可以指定它的位置，`rfid_log_file=None` 则关闭它。如果设置了 `log_file=None`，又没有指定 RFID 日志的路径，就不会创建 RFID 日志。

## 光束遮断之后才读到 RFID

融合检测器在光束被遮断后等待 RFID，默认每 50 ms 检查一次，最多等待 10 秒。超时之后，它报告一只未知的动物，并继续扫描，直到识别出身份或动物离开。

如果后来才识别出身份，检测器会发出 `ANIMAL_IDENTIFIED`，调度器在当前 trial 结束后才切换到这个身份。已有的 trial 数据仍然属于之前的动物。第一次确认的身份在动物离开之前不再改变。

## 不使用 loguru

没有 loguru 时，mxbiflow 不输出任何日志。它的日志仍然可以用标准库的 handler 自行处理。
