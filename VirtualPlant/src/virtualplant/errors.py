class VirtualPlantError(Exception):
    """框架内所有可预期错误的基类。"""


class ConfigError(VirtualPlantError):
    """YAML 或插件配置有误。"""


class UnknownNameError(VirtualPlantError):
    """引用了不存在的参数、故障或预设。"""


class ParamValueError(VirtualPlantError):
    """参数值类型错误。"""


class ParamRangeError(ParamValueError):
    """参数值超出声明的上下限。"""


class OutputLockedError(VirtualPlantError):
    """保护锁存期间拒绝开启输出。"""
