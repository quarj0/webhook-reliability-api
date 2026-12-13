#!/usr/bin/env bash
set -Eeuo pipefail
sdk="$1"
version="$2"
cd "sdk/$sdk"
tmp="$(mktemp -d)"
pid=""
trap 'if [[ -n "$pid" ]]; then kill "$pid" 2>/dev/null || true; fi; rm -rf -- "$tmp"' EXIT

tls_ready() {
  openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=localhost \
    -addext 'subjectAltName=DNS:localhost' -out "$tmp/cert.pem" -keyout "$tmp/key.pem"
  python3 "$1" "$tmp/cert.pem" "$tmp/key.pem" "$tmp/port" &
  pid=$!
  for _ in {1..25}; do
    [[ -s "$tmp/port" ]] && break
    sleep 0.2
  done
  test -s "$tmp/port"
  url="https://localhost:$(cat "$tmp/port")"
}

case "$sdk" in
  cpp)
    cmake -S . -B "$tmp/build" -DCMAKE_BUILD_TYPE=Release -DCMAKE_IGNORE_PREFIX_PATH=/usr/local
    cmake --build "$tmp/build" --parallel 2
    ctest --test-dir "$tmp/build" --output-on-failure
    cmake --install "$tmp/build" --prefix "$tmp/installed"
    cmake -S tests/installed -B "$tmp/consumer" \
      -DCMAKE_PREFIX_PATH="$tmp/installed" -DCMAKE_IGNORE_PREFIX_PATH=/usr/local
    cmake --build "$tmp/consumer" --parallel 2
    "$tmp/consumer/consumer"
    ;;
  php)
    export COMPOSER_DISABLE_NETWORK=1 COMPOSER_ALLOW_SUPERUSER=1
    php -v
    composer validate --strict
    composer install --no-interaction --no-plugins --no-scripts
    find src tests -name '*.php' -exec php -l '{}' \;
    tls_ready tests/tls_fixture.py
    NO_PROXY=localhost php -d "curl.cainfo=$tmp/cert.pem" tests/contract.php "$url"
    ;;
  java)
    case "$version" in 17|21) ;; *) exit 2 ;; esac
    export JAVA_HOME="/usr/lib/jvm/java-$version-openjdk-amd64"
    export PATH="$JAVA_HOME/bin:$PATH"
    java -version
    mvn --batch-mode --no-transfer-progress verify
    mvn --batch-mode --no-transfer-progress org.apache.maven.plugins:maven-dependency-plugin:3.8.1:build-classpath -DincludeScope=runtime -Dmdep.outputFile=target/runtime-classpath
    classpath="target/hookstride-java-0.1.0-SNAPSHOT.jar:$(cat target/runtime-classpath)"
    javac --release 17 -encoding UTF-8 -cp "$classpath" -d target consumer/ConsumerSmoke.java
    java -cp "$classpath:target" ConsumerSmoke
    ;;
  ruby)
    ruby --version
    find lib test -name '*.rb' -exec ruby -c '{}' \;
    gem build --strict hookstride.gemspec --output "$tmp/hookstride.gem"
    gem install --local --no-document --install-dir "$tmp/gems" "$tmp/hookstride.gem"
    GEM_PATH="$tmp/gems:$(gem env gempath)"
    export GEM_PATH
    tls_ready test/tls_fixture.py
    SSL_CERT_FILE="$tmp/cert.pem" ruby test/contract.rb "$url"
    ;;
  *) exit 2 ;;
esac
