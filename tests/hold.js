// Use the original Audatown Testflow runner to skip third-party validation
// and keep Qt's event loop available during external integration tests.
function main() {
    api.testflow.runTestCase({
        name: "AudioControl", description: "External client integration",
        steps: [{ name: "Serve the external clients", func: function () {
            api.testflow.sleep(1800000)
        }}]
    })
}
