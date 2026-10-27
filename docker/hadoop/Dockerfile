# syntax=docker/dockerfile:1
# ARM64 Hadoop image built from the official Apache binary distribution.
# Hadoop 3.4.3 is the newest 3.4.x release that ships an -aarch64 tarball
# (3.4.1 and 3.4.2 do not). Java 11 is an officially supported Hadoop 3.4 runtime.
ARG JAVA_IMAGE=eclipse-temurin:11.0.31_11-jre-jammy

FROM ${JAVA_IMAGE} AS fetch
ARG HADOOP_VERSION=3.4.3
# SHA-512 from https://downloads.apache.org/hadoop/common/hadoop-3.4.3/hadoop-3.4.3-aarch64.tar.gz.sha512
# (identical on archive.apache.org)
ARG HADOOP_SHA512=2f5c1719b801eedecc5bbed0d4c6d61d7c4850dbb5944fb79da24474f694cb5d0f00b07d1b54cade83f6ca492e1697225f47737cc1a4478ca04102062cf314d5
# Tarball is fetched by docker/hadoop/fetch.sh (resumable); the checksum is re-verified here.
COPY hadoop/dist/hadoop-${HADOOP_VERSION}-aarch64.tar.gz /tmp/hadoop.tar.gz
RUN echo "${HADOOP_SHA512}  /tmp/hadoop.tar.gz" | sha512sum -c - \
 && mkdir /opt/hadoop \
 && tar -xzf /tmp/hadoop.tar.gz -C /opt/hadoop --strip-components=1 \
 && rm -rf /opt/hadoop/share/doc

FROM ${JAVA_IMAGE}
ENV HADOOP_HOME=/opt/hadoop \
    HADOOP_CONF_DIR=/opt/hadoop/etc/hadoop \
    JAVA_HOME=/opt/java/openjdk \
    PATH=/opt/hadoop/bin:/opt/hadoop/sbin:/opt/java/openjdk/bin:$PATH
COPY --from=fetch /opt/hadoop /opt/hadoop
COPY conf/hadoop/ /opt/hadoop/etc/hadoop/
COPY hadoop/entrypoint.sh /usr/local/bin/entrypoint.sh
RUN groupadd -g 10001 hadoop \
 && useradd -u 10001 -g hadoop -m -s /bin/bash hadoop \
 && mkdir -p /hadoop/dfs/name /hadoop/dfs/data /opt/hadoop/logs \
 && chown -R hadoop:hadoop /hadoop /opt/hadoop/logs \
 && chmod +x /usr/local/bin/entrypoint.sh
USER hadoop
WORKDIR /home/hadoop
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
