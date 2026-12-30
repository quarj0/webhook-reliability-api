// Source examples and package coordinates mirror the immutable public SDK revision below.
// Registry installation instructions must be updated only after actual registry verification.
export const sdkSourceRevision = "22793b656bd1564818fd3a5336a5fda0e5c1d385";
export const sdkSourceCheckout = `git clone https://github.com/quarj0/hookstride-sdks.git\ncd hookstride-sdks\ngit checkout ${sdkSourceRevision}`;
export const publishedLegacyGo = { version: "v0.1.0", apiVersion: "v1", install: "go get github.com/quarj0/hookstride-sdks/sdk/go@v0.1.0" } as const;

export const languageSdkExamples = [
  {
    "id": "python",
    "name": "Python",
    "runtime": "Python 3.11+",
    "code": "import os\n\nfrom hookstride import Hookstride\n\nclient = Hookstride(os.environ[\"HOOKSTRIDE_API_KEY\"])\nresult = client.send_event(\n    endpoint=os.environ[\"HOOKSTRIDE_DESTINATION_ID\"],\n    event_type=\"order.paid\",\n    payload={\"order_id\": \"123\"},\n    idempotency_key=\"order-123-paid\",\n)\nprint(result.event[\"id\"], result.event[\"status\"], result.created)\nif result.event[\"status\"] == \"held_for_credits\":\n    print(\"Held until\", result.event[\"credit_hold_expires_at\"])",
    "development": "dev = Hookstride(os.environ[\"HOOKSTRIDE_DEV_API_KEY\"],\n                  base_url=\"https://api-dev.hookstride.com\", api_version=\"v2\")"
  },
  {
    "id": "node",
    "name": "Node.js",
    "runtime": "JavaScript and TypeScript · Node.js 22+",
    "code": "import { Hookstride } from \"hookstride\";\n\nconst client = new Hookstride({ apiKey: process.env.HOOKSTRIDE_API_KEY });\nconst { event, created } = await client.sendEvent({\n  endpoint: process.env.HOOKSTRIDE_DESTINATION_ID,\n  eventType: \"order.paid\",\n  payload: { orderId: \"123\" },\n  idempotencyKey: \"order-123-paid\",\n});\nconsole.log(event.id, event.status, created);\nif (event.status === \"held_for_credits\") {\n  console.log(\"Held until\", event.credit_hold_expires_at);\n}",
    "development": "const dev = new Hookstride({\n  apiKey: process.env.HOOKSTRIDE_DEV_API_KEY,\n  baseUrl: \"https://api-dev.hookstride.com\",\n  apiVersion: \"v2\",\n});"
  },
  {
    "id": "go",
    "name": "Go",
    "runtime": "Go 1.23+",
    "code": "import (\n    \"context\"\n    \"os\"\n\n    hookstride \"github.com/quarj0/hookstride-sdks/sdk/go\"\n)\n\nclient, err := hookstride.New(hookstride.Config{\n    APIKey: os.Getenv(\"HOOKSTRIDE_API_KEY\"),\n})\nif err != nil {\n    return err\n}\nresult, err := client.SendEventReceipt(context.Background(), hookstride.EventInput{\n    Endpoint:       os.Getenv(\"HOOKSTRIDE_DESTINATION_ID\"),\n    EventType:      \"order.paid\",\n    Payload:        map[string]string{\"order_id\": \"123\"},\n    IdempotencyKey: \"order-123-paid\",\n})\nif err != nil {\n    return err\n}\n// Record result.Event.ID and result.Event.Status.\n// If held, retain result.Event.CreditHoldExpiresAt.\n// result.Created is false for an idempotent duplicate.",
    "development": "dev, err := hookstride.NewWithAPIVersion(hookstride.Config{\n    APIKey: os.Getenv(\"HOOKSTRIDE_DEV_API_KEY\"),\n    BaseURL: \"https://api-dev.hookstride.com\",\n}, \"v2\")\nif err != nil { return err }\n// Use dev.SendEventReceipt(ctx, input) for the hold deadline."
  },
  {
    "id": "php",
    "name": "PHP",
    "runtime": "PHP 8.2+ with cURL",
    "code": "<?php\nrequire __DIR__ . '/vendor/autoload.php';\n\n$client = new Hookstride\\Client(getenv('HOOKSTRIDE_API_KEY') ?: '');\n$result = $client->sendEvent(\n    endpoint: getenv('HOOKSTRIDE_DESTINATION_ID') ?: '',\n    eventType: 'order.completed',\n    payload: ['order_id' => 'order-42'],\n    idempotencyKey: 'order-42-completed',\n);\necho $result['event']['id'], ' ', $result['event']['status'];\nif ($result['event']['status'] === 'held_for_credits') {\n    echo ' Held until ', $result['event']['credit_hold_expires_at'];\n}",
    "development": "$dev = new Hookstride\\Client(\n    getenv('HOOKSTRIDE_DEV_API_KEY') ?: '',\n    baseUrl: 'https://api-dev.hookstride.com',\n    apiVersion: 'v2',\n);"
  },
  {
    "id": "java",
    "name": "Java",
    "runtime": "Java 17+ with Maven",
    "code": "import com.fasterxml.jackson.databind.ObjectMapper;\nimport com.hookstride.sdk.HookstrideClient;\n\nvar client = new HookstrideClient(System.getenv(\"HOOKSTRIDE_API_KEY\"));\nvar event = client.sendEvent(\n    System.getenv(\"HOOKSTRIDE_DESTINATION_ID\"),\n    \"order.paid\",\n    new ObjectMapper().createObjectNode().put(\"orderId\", \"123\"),\n    \"order-123-paid\");\nSystem.out.println(event.eventId() + \" \" + event.status());\nif (\"held_for_credits\".equals(event.status())) {\n    System.out.println(\"Held until \" + event.creditHoldExpiresAt());\n}",
    "development": "import java.net.URI;\n\nvar dev = new HookstrideClient(System.getenv(\"HOOKSTRIDE_DEV_API_KEY\"),\n    URI.create(\"https://api-dev.hookstride.com\"), \"v2\");"
  },
  {
    "id": "rust",
    "name": "Rust",
    "runtime": "Async Rust with Cargo",
    "code": "use hookstride::{Hookstride, SendEvent};\nuse serde_json::json;\n\nlet api_key = std::env::var(\"HOOKSTRIDE_API_KEY\")?;\nlet destination = std::env::var(\"HOOKSTRIDE_DESTINATION_ID\")?;\nlet client = Hookstride::new(&api_key)?;\nlet payload = json!({\"order_id\": \"order_123\"});\n\nlet accepted = client.send_event(SendEvent {\n    endpoint: &destination,\n    event_type: \"order.completed\",\n    payload: &payload,\n    idempotency_key: \"order_123-completed\",\n}).await?;\n\nprintln!(\"Accepted event: {} {}\", accepted.event.id, accepted.event.status);\nif let Some(deadline) = &accepted.event.credit_hold_expires_at {\n    println!(\"Held until {deadline}\");\n}",
    "development": "use hookstride::ApiVersion;\n\nlet dev_key = std::env::var(\"HOOKSTRIDE_DEV_API_KEY\")?;\nlet dev = Hookstride::with_origin_and_version(\n    &dev_key, \"https://api-dev.hookstride.com\", ApiVersion::V2,\n)?;"
  },
  {
    "id": "cpp",
    "name": "C++",
    "runtime": "C++20 with CMake",
    "code": "#include <cstdlib>\n#include <hookstride/hookstride.hpp>\n#include <iostream>\n\nint main() {\n    const auto* key = std::getenv(\"HOOKSTRIDE_API_KEY\");\n    const auto* destination = std::getenv(\"HOOKSTRIDE_DESTINATION_ID\");\n    if (!key || !destination) return 1;\n\n    try {\n        const hookstride::client sdk(key);\n        const auto event = sdk.send_event({\n            destination,\n            \"order.paid\",\n            {{\"order_id\", \"123\"}, {\"amount\", 250}},\n            \"order-paid-123\",\n        });\n        std::cout << event.id << ' ' << event.status << '\\n';\n        if (event.status == \"held_for_credits\") {\n            std::cout << \"Held until \" << event.credit_hold_expires_at << '\\n';\n        }\n    } catch (const hookstride::request_error& failure) {\n        std::cerr << \"Event request failed (HTTP \" << failure.http_status() << \")\\n\";\n        return 1;\n    } catch (const std::exception&) {\n        std::cerr << \"Could not confirm event submission\\n\";\n        return 1;\n    }\n}",
    "development": "const auto* key = std::getenv(\"HOOKSTRIDE_DEV_API_KEY\");\nif (!key) return 1;\nconst hookstride::client dev(key, hookstride::client_options{\n    .base_url = \"https://api-dev.hookstride.com\",\n    .api_version = \"v2\",\n});"
  },
  {
    "id": "ruby",
    "name": "Ruby",
    "runtime": "Ruby 3.2+",
    "code": "require \"hookstride\"\n\nclient = Hookstride::Client.new(api_key: ENV.fetch(\"HOOKSTRIDE_API_KEY\"))\nresult = client.send_event(\n  endpoint: ENV.fetch(\"HOOKSTRIDE_DESTINATION_ID\"),\n  event_type: \"order.completed\",\n  payload: { order_id: \"order-42\" },\n  idempotency_key: \"order-42-completed\"\n)\nevent = result.fetch(:event)\nputs \"#{event.fetch(\"id\")} #{event.fetch(\"status\")}\"\nputs \"Held until #{event.fetch(\"credit_hold_expires_at\")}\" if event[\"status\"] == \"held_for_credits\"",
    "development": "dev = Hookstride::Client.new(\n  api_key: ENV.fetch(\"HOOKSTRIDE_DEV_API_KEY\"),\n  base_url: \"https://api-dev.hookstride.com\",\n  api_version: \"v2\"\n)"
  }
] as const;

export const languageSdkSetup = {
  "python": {
    "note": "Install from the SDK source into your application's Python environment. Run from the SDK checkout root.",
    "commands": [
      [
        "Install from source",
        "python -m pip install ./sdk/python"
      ]
    ],
    "coordinate": "PyPI: hookstride",
    "distribution": "Source installation · API v2 default"
  },
  "node": {
    "note": "From your Node.js project, install the local package. Replace /absolute/path with your SDK checkout path. The package includes TypeScript types.",
    "commands": [
      [
        "Install from source",
        "npm install /absolute/path/to/hookstride-sdks/sdk/node"
      ]
    ],
    "coordinate": "npm: hookstride (JavaScript + TypeScript)",
    "distribution": "Source installation · API v2 default"
  },
  "go": {
    "note": "Run these commands in your application’s Go module. Replace /absolute/path with the pinned SDK checkout. The source client supports API v2; the separately published legacy v0.1.0 module does not.",
    "commands": [
      [
        "Install current source",
        "go mod edit -replace github.com/quarj0/hookstride-sdks/sdk/go=/absolute/path/to/hookstride-sdks/sdk/go\ngo mod edit -require github.com/quarj0/hookstride-sdks/sdk/go@v0.0.0"
      ]
    ],
    "coordinate": "Go module: github.com/quarj0/hookstride-sdks/sdk/go",
    "distribution": "Source installation · published legacy v0.1.0 (API v1 only)"
  },
  "php": {
    "note": "Enable cURL and install Composer. Run from the SDK checkout root, then save and run the example in sdk/php so it can load vendor/autoload.php.",
    "commands": [
      [
        "Install from source",
        "cd sdk/php\ncomposer install"
      ]
    ],
    "coordinate": "Composer: hookstride/php",
    "distribution": "Source installation · API v2 default"
  },
  "java": {
    "note": "Install the SDK into your local Maven repository from the SDK checkout root, then add this dependency inside your application's pom.xml.",
    "commands": [
      [
        "Build and install locally",
        "mvn -f sdk/java/pom.xml install"
      ],
      [
        "Add to pom.xml",
        "<dependency>\n  <groupId>com.hookstride</groupId>\n  <artifactId>hookstride-java</artifactId>\n  <version>0.2.0</version>\n</dependency>"
      ]
    ],
    "coordinate": "Maven: com.hookstride:hookstride-java",
    "distribution": "Source installation · API v2 default"
  },
  "rust": {
    "note": "Add the SDK as a local path dependency in your application's Cargo.toml. Replace /absolute/path with your SDK checkout path. Run the example inside an async function with a runtime such as Tokio.",
    "commands": [
      [
        "Add to Cargo.toml",
        "[dependencies]\nhookstride = { path = \"/absolute/path/to/hookstride-sdks/sdk/rust\" }\nserde_json = \"1\""
      ]
    ],
    "coordinate": "Cargo: hookstride",
    "distribution": "Source installation · API v2 default"
  },
  "cpp": {
    "note": "Install the C++20 compiler, CMake 3.21+, libcurl 7.85+ with HTTPS, OpenSSL 3, and nlohmann/json 3.10+. Run these commands at the checkout root. Pass the installation directory to your application's CMAKE_PREFIX_PATH.",
    "commands": [
      [
        "Build and install locally",
        "cmake -S sdk/cpp -B build/hookstride-cpp -DCMAKE_BUILD_TYPE=Release\ncmake --build build/hookstride-cpp\ncmake --install build/hookstride-cpp --prefix \"$PWD/build/hookstride-cpp-install\""
      ],
      [
        "Link from CMake",
        "find_package(hookstride 0.2 CONFIG REQUIRED)\ntarget_link_libraries(your_app PRIVATE hookstride::hookstride)"
      ]
    ],
    "coordinate": "CMake: hookstride::hookstride",
    "distribution": "Source installation · API v2 default"
  },
  "ruby": {
    "note": "Build and install the gem from the SDK checkout root, then require it in your Ruby app.",
    "commands": [
      [
        "Build and install locally",
        "cd sdk/ruby\ngem build hookstride.gemspec\ngem install --local ./hookstride-0.2.0.gem"
      ]
    ],
    "coordinate": "RubyGems: hookstride",
    "distribution": "Source installation · API v2 default"
  }
} as const;
