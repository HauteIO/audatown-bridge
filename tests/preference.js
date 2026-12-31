// SPDX-License-Identifier: GPL-3.0-only
// Testflow. Use an isolated profile with mode 2 (Transport), English or Spanish.
function check(value, label) {
    if (!value) {
        api.testflow.fatal("AudioControl " + label)
    }
}
function main() {
    api.testflow.runTestCase({
        name: "AudioControl", description: "Change access in General preferences",
        steps: [{ name: "Select read-only for the next launch", func: function () {
            api.testflow.sleep(600)
            api.dispatcher.dispatch("command://app/preferences")
            api.testflow.sleep(1000)
            var nav = api.navigation
            var panels = nav.panels("DialogView")
            var target = ""
            for (var i = 0; i < panels.length; ++i) {
                if (panels[i].enabled && panels[i].name.indexOf("AudioControl") === 0)
                    target = panels[i].name
            }
            check(target.length > 0, "section missing in General")
            api.log.info("AudioControl preferences " + target)
            check(nav.triggerControl("DialogView", target, "AudioControlStartup", 2000), "selector unavailable")
            api.testflow.sleep(500)
            api.log.info("AudioControl before " + nav.activePanel() + " " + nav.activeControl())
            nav.up()
            api.testflow.sleep(150)
            api.log.info("AudioControl after " + nav.activePanel() + " " + nav.activeControl())
            nav.trigger()
            api.testflow.sleep(500)
            check(nav.triggerControl("DialogView", "ButtonBox", [-1, 1], 2000), "apply button unavailable")
            api.testflow.sleep(700)
        }}]
    })
}
