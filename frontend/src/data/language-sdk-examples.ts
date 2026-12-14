// Submission examples mirror the source SDK READMEs.
export const languageSdkExamples = [
  {
    "id": "python",
    "name": "Python",
    "runtime": "Python 3.11+",
    "code": "import os\n\nfrom hookstride import Hookstride\n\nclient = Hookstride(os.environ[\"HOOKSTRIDE_API_KEY\"])\nresult = client.send_event(\n    endpoint=os.environ[\"HOOKSTRIDE_DESTINATION_ID\"],\n    event_type=\"order.paid\",\n    payload={\"order_id\": \"123\"},\n    idempotency_key=\"order-123-paid\",\n)\nprint(result.event[\"id\"], result.created)"
  },
  {
    "id": "node",
    "name": "Node.js",
    "runtime": "JavaScript and TypeScript · Node.js 22+",
    "code": "import { Hookstride } from \"@hookstride/node\";\n\nconst client = new Hookstride({ apiKey: process.env.HOOKSTRIDE_API_KEY });\nconst { event, created } = await client.sendEvent({\n  endpoint: process.env.HOOKSTRIDE_DESTINATION_ID,\n  eventType: \"order.paid\",\n  payload: { orderId: \"123\" },\n  idempotencyKey: \"order-123-paid\",\n});\nconsole.log(event.id, created);"
  },
  {
    "id": "go",
    "name": "Go",
    "runtime": "Go 1.23+",
    "code": "import (\n    \"context\"\n    \"os\"\n\n    hookstride \"github.com/quarj0/hookstride-sdks/sdk/go\"\n)\n\nclient, err := hookstride.New(hookstride.Config{\n    APIKey: os.Getenv(\"HOOKSTRIDE_API_KEY\"),\n})\nif err != nil {\n    return err\n}\nresult, err := client.SendEvent(context.Background(), hookstride.EventInput{\n    Endpoint:       os.Getenv(\"HOOKSTRIDE_DESTINATION_ID\"),\n    EventType:      \"order.paid\",\n    Payload:        map[string]string{\"order_id\": \"123\"},\n    IdempotencyKey: \"order-123-paid\",\n})\nif err != nil {\n    return err\n}\n// result.Event.ID identifies the accepted event. Created is false for a replay."
  },
  {
    "id": "php",
    "name": "PHP",
    "runtime": "PHP 8.2+ with cURL",
    "code": "<?php\nrequire __DIR__ . '/vendor/autoload.php';\n\n$client = new Hookstride\\Client(getenv('HOOKSTRIDE_API_KEY') ?: '');\n$result = $client->sendEvent(\n    endpoint: 'DESTINATION_UUID',\n    eventType: 'order.completed',\n    payload: ['order_id' => 'order-42'],\n    idempotencyKey: 'order-42-completed',\n);\necho $result['event']['id'];"
  },
  {
    "id": "java",
    "name": "Java",
    "runtime": "Java 17+ with Maven",
    "code": "import com.fasterxml.jackson.databind.ObjectMapper;\nimport com.hookstride.sdk.HookstrideClient;\n\nvar client = new HookstrideClient(System.getenv(\"HOOKSTRIDE_API_KEY\"));\nvar event = client.sendEvent(\n    System.getenv(\"HOOKSTRIDE_DESTINATION_ID\"),\n    \"order.paid\",\n    new ObjectMapper().createObjectNode().put(\"orderId\", \"123\"),\n    \"order-123-paid\");\nSystem.out.println(event.eventId());"
  },
  {
    "id": "rust",
    "name": "Rust",
    "runtime": "Async Rust with Cargo",
    "code": "use hookstride::{Hookstride, SendEvent};\nuse serde_json::json;\n\nlet api_key = std::env::var(\"HOOKSTRIDE_API_KEY\")?;\nlet destination = std::env::var(\"HOOKSTRIDE_DESTINATION_ID\")?;\nlet client = Hookstride::new(&api_key)?;\nlet payload = json!({\"order_id\": \"order_123\"});\n\nlet accepted = client.send_event(SendEvent {\n    endpoint: &destination,\n    event_type: \"order.completed\",\n    payload: &payload,\n    idempotency_key: \"order_123-completed\",\n}).await?;\n\nprintln!(\"Accepted event: {}\", accepted.event.id);"
  },
  {
    "id": "cpp",
    "name": "C++",
    "runtime": "C++20 with CMake",
    "code": "#include <cstdlib>\n#include <hookstride/hookstride.hpp>\n#include <iostream>\n\nint main() {\n    const auto* key = std::getenv(\"HOOKSTRIDE_API_KEY\");\n    const auto* destination = std::getenv(\"HOOKSTRIDE_DESTINATION_ID\");\n    if (!key || !destination) return 1;\n\n    try {\n        const hookstride::client sdk(key);\n        const auto event = sdk.send_event({\n            destination,\n            \"order.paid\",\n            {{\"order_id\", \"123\"}, {\"amount\", 250}},\n            \"order-paid-123\",\n        });\n        std::cout << event.id << ' ' << event.status << '\\n';\n    } catch (const hookstride::request_error& failure) {\n        std::cerr << \"Event request failed (HTTP \" << failure.http_status() << \")\\n\";\n        return 1;\n    } catch (const std::exception&) {\n        std::cerr << \"Could not confirm event submission\\n\";\n        return 1;\n    }\n}"
  },
  {
    "id": "ruby",
    "name": "Ruby",
    "runtime": "Ruby 3.2+",
    "code": "require \"hookstride\"\n\nclient = Hookstride::Client.new(api_key: ENV.fetch(\"HOOKSTRIDE_API_KEY\"))\nresult = client.send_event(\n  endpoint: \"DESTINATION_UUID\",\n  event_type: \"order.completed\",\n  payload: { order_id: \"order-42\" },\n  idempotency_key: \"order-42-completed\"\n)\nputs result.fetch(:event).fetch(\"id\")"
  }
] as const;

// Setup mirrors the SDK guides in public source revision f469bf011418baf9665dbe0c3ae3a23089ad5999.
export const languageSdkSetup = {
  "python": {
    "note": "Install from the SDK source into your application's Python environment. Run from the SDK checkout root.",
    "commands": [
      [
        "Install from source",
        "python -m pip install ./sdk/python"
      ]
    ]
  },
  "node": {
    "note": "From your Node.js project, install the local package. Replace /absolute/path with your SDK checkout path. The package includes TypeScript types.",
    "commands": [
      [
        "Install from source",
        "npm install /absolute/path/to/hookstride-sdks/sdk/node"
      ]
    ]
  },
  "go": {
    "note": "Run this in your application's Go module. If starting a new application, run go mod init first.",
    "commands": [
      [
        "Install",
        "go get github.com/quarj0/hookstride-sdks/sdk/go@v0.1.0"
      ]
    ]
  },
  "php": {
    "note": "Enable cURL and install Composer. Run from the SDK checkout root, then save and run the example in sdk/php so it can load vendor/autoload.php.",
    "commands": [
      [
        "Install from source",
        "cd sdk/php\ncomposer install"
      ]
    ]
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
        "<dependency>\n  <groupId>com.hookstride</groupId>\n  <artifactId>hookstride-java</artifactId>\n  <version>0.1.0-SNAPSHOT</version>\n</dependency>"
      ]
    ]
  },
  "rust": {
    "note": "Add the SDK as a local path dependency in your application's Cargo.toml. Replace /absolute/path with your SDK checkout path. Run the example inside an async function with a runtime such as Tokio.",
    "commands": [
      [
        "Add to Cargo.toml",
        "[dependencies]\nhookstride = { path = \"/absolute/path/to/hookstride-sdks/sdk/rust\" }\nserde_json = \"1\""
      ]
    ]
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
        "find_package(hookstride CONFIG REQUIRED)\ntarget_link_libraries(your_app PRIVATE hookstride::hookstride)"
      ]
    ]
  },
  "ruby": {
    "note": "Build and install the gem from the SDK checkout root, then require it in your Ruby app.",
    "commands": [
      [
        "Build and install locally",
        "cd sdk/ruby\ngem build hookstride.gemspec\ngem install --local ./hookstride-0.1.0.pre.1.gem"
      ]
    ]
  }
} as const;
