FROM debian:trixie-slim AS builder
ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y \
    gcc-14 g++-14 make cmake python3 python3-venv \
    && update-alternatives --install /usr/bin/gcc gcc /usr/bin/gcc-14 100 \
    && update-alternatives --install /usr/bin/g++ g++ /usr/bin/g++-14 100 \
    && rm -rf /var/lib/apt/lists/*

ENV VIRTUAL_ENV=/opt/venv
RUN python3 -m venv $VIRTUAL_ENV
ENV PATH="$VIRTUAL_ENV/bin:$PATH"
RUN pip install "conan<2.0.0"

WORKDIR /app
COPY engine/conanfile.txt engine/CMakeLists.txt ./
COPY engine/conan_profiles/ ./conan_profiles/
RUN mkdir build && cd build && conan install .. -pr ../conan_profiles/default --build=missing

COPY engine/src/ ./src/
RUN cd build && cmake .. -DCMAKE_BUILD_TYPE=Release && cmake --build .

FROM debian:trixie-slim AS runner

RUN apt-get update && apt-get install -y \
    python3 \
    python3-pip \
    python3-venv \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY --from=builder /app/build/bin/pdf_comparator ./engine_bin

COPY api/requirements.txt .
RUN pip install --no-cache-dir --break-system-packages -r requirements.txt

COPY api/ ./api

EXPOSE 8000

CMD ["uvicorn", "api.src.main:app", "--host", "0.0.0.0", "--port", "8000"]