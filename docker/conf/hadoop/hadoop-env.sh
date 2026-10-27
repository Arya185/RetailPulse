export JAVA_HOME=/opt/java/openjdk
export HADOOP_HEAPSIZE_MAX=256m
export HDFS_NAMENODE_OPTS="-Xms256m -Xmx512m"
export HDFS_DATANODE_OPTS="-Xms128m -Xmx256m"
export HADOOP_LOG_DIR=/opt/hadoop/logs
# Send logs to the console so `docker logs` shows them.
export HADOOP_ROOT_LOGGER=INFO,console
