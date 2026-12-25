FROM ubuntu:24.04

# Noble supplies Subversion 1.14. Build a reader matching the host's release
# family instead of serving newer FSFS repositories through SVN 1.9.
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends subversion ca-certificates \
    && svnserve --version --quiet | grep -E '^1[.]14[.]' \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /srv/svn/masked-dumps

ENV LANG=C.UTF-8 LC_ALL=C.UTF-8 HOME=/tmp
WORKDIR /srv/svn
USER 1000:1000
EXPOSE 3690

ENTRYPOINT ["/usr/bin/svnserve"]
CMD ["--daemon", "--foreground", "--root=/srv/svn", "--listen-host=0.0.0.0", "--listen-port=3690"]
