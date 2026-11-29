# qra test/runtime image.
# Build:  docker build -t qra:dev .
# Test:   docker run --rm qra:dev
# CLI:    docker run --rm qra:dev qra --help

# TODO 1: 基础镜像，选 Python 3.13 的 slim 版本（体积小）
FROM  python:3.13-slim


# TODO 2: 容器里的工作目录设为 /app
WORKDIR /app

# TODO 3: 先只复制"安装依赖需要的文件"（pyproject.toml、README.md、src/），再 pip install ".[dev]"
#         想一想：为什么不一上来就 COPY . . ？（答在 results 的 ④）
COPY   src/ src/
COPY pyproject.toml .
COPY README.md .
RUN pip install ".[dev]"

# TODO 4: 再复制测试目录
COPY tests/ tests

# TODO 5: 默认命令：跑全部测试（用 JSON 数组写法）
CMD ["pytest","-q"]
