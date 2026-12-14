package com.osasuwu.like_spotify

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import javax.xml.parsers.DocumentBuilderFactory
import org.w3c.dom.Element

/**
 * The listener comes back by itself after a reboot and after an in-place
 * update, and the home screen calls it on only while it runs (#304).
 */
class ListenerResumeTest {

    private val packageReplaced = "android.intent.action.MY_PACKAGE_REPLACED"
    private val bootCompleted = "android.intent.action.BOOT_COMPLETED"
    private val lockedBootCompleted = "android.intent.action.LOCKED_BOOT_COMPLETED"

    @Test
    fun `an update resumes a listener that was on`() {
        assertTrue(ListenerResume.shouldResumeOn(packageReplaced, enabled = true))
    }

    @Test
    fun `a boot resumes a listener that was on`() {
        assertTrue(ListenerResume.shouldResumeOn(bootCompleted, enabled = true))
        assertTrue(ListenerResume.shouldResumeOn(lockedBootCompleted, enabled = true))
    }

    @Test
    fun `a listener the user switched off stays off`() {
        assertFalse(ListenerResume.shouldResumeOn(packageReplaced, enabled = false))
        assertFalse(ListenerResume.shouldResumeOn(bootCompleted, enabled = false))
    }

    @Test
    fun `any other broadcast starts nothing`() {
        assertFalse(ListenerResume.shouldResumeOn("android.intent.action.PACKAGE_REPLACED", enabled = true))
        assertFalse(ListenerResume.shouldResumeOn(null, enabled = true))
    }

    /** Handling an action is no use unless the manifest delivers it. */
    @Test
    fun `the receiver is registered for every action it resumes on`() {
        var dir: File? = File(System.getProperty("user.dir")).absoluteFile
        while (dir != null && !File(dir, "src/main/AndroidManifest.xml").isFile) dir = dir.parentFile
        checkNotNull(dir) { "no src/main/AndroidManifest.xml above ${System.getProperty("user.dir")}" }
        val doc = DocumentBuilderFactory.newInstance()
            .apply { isNamespaceAware = true }
            .newDocumentBuilder()
            .parse(File(dir, "src/main/AndroidManifest.xml"))
        val android = "http://schemas.android.com/apk/res/android"
        val receivers = doc.getElementsByTagName("receiver")
        val receiver = (0 until receivers.length)
            .map { receivers.item(it) as Element }
            .single { it.getAttributeNS(android, "name") == ".BootCompletedReceiver" }
        val actions = receiver.getElementsByTagName("action")
        val declared = (0 until actions.length)
            .map { (actions.item(it) as Element).getAttributeNS(android, "name") }
            .toSet()
        assertEquals(emptySet<String>(), ListenerResume.RESUME_ACTIONS - declared)
    }

    private class StartSpy(private val accepted: Boolean) : () -> Boolean {
        var calls = 0
        override fun invoke(): Boolean {
            calls++
            return accepted
        }
    }

    @Test
    fun `opening the app with the listener running shows it on and starts nothing`() {
        val start = StartSpy(accepted = true)
        assertTrue(ListenerResume.isListening(enabled = true, running = true, start = start))
        assertEquals(0, start.calls)
    }

    @Test
    fun `opening the app with the listener on but not running starts it`() {
        val start = StartSpy(accepted = true)
        assertTrue(ListenerResume.isListening(enabled = true, running = false, start = start))
        assertEquals(1, start.calls)
    }

    /** The saved flag alone must not make the home screen say on (#304). */
    @Test
    fun `a refused start shows the listener off`() {
        val start = StartSpy(accepted = false)
        assertFalse(ListenerResume.isListening(enabled = true, running = false, start = start))
        assertEquals(1, start.calls)
    }

    @Test
    fun `opening the app with the listener switched off shows it off and starts nothing`() {
        val start = StartSpy(accepted = true)
        assertFalse(ListenerResume.isListening(enabled = false, running = false, start = start))
        assertEquals(0, start.calls)
    }
}
