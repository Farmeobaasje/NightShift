FROM python:3.12-slim
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources && apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends python3-pyqt5.qtquick python3-pyqt5 qml-module-qtquick2 qml-module-qtquick-controls2 qml-module-qtquick-layouts qml-module-qtquick-window2 fonts-dejavu-core xvfb xauth && rm -rf /var/lib/apt/lists/*
ENV QT_QUICK_BACKEND=software HOME=/tmp
USER nobody
ENTRYPOINT ["xvfb-run","-a","/usr/bin/python3","-IB","/probe.py"]
