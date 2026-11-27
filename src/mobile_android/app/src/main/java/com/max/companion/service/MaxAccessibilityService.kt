package com.max.companion.service

import android.accessibilityservice.AccessibilityService
import android.content.Intent
import android.util.Log
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo

class MaxAccessibilityService : AccessibilityService() {

    companion object {
        private const val TAG = "MAX.Accessibility"
        var instance: MaxAccessibilityService? = null
    }

    override fun onServiceConnected() {
        super.onServiceConnected()
        instance = this
        Log.i(TAG, "MAX Accessibility Automation Service Connected.")
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        // Monitors screen node changes for UI automation tracking
    }

    override fun onInterrupt() {
        Log.w(TAG, "MAX Accessibility Service Interrupted.")
    }

    fun launchAppByPackage(packageName: String): Boolean {
        return try {
            val launchIntent = packageManager.getLaunchIntentForPackage(packageName)
            if (launchIntent != null) {
                launchIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                startActivity(launchIntent)
                true
            } else {
                Log.e(TAG, "App package not found: $packageName")
                false
            }
        } catch (e: Exception) {
            Log.e(TAG, "Error launching app $packageName: ${e.message}")
            false
        }
    }

    fun findAndClickNodeByText(text: String): Boolean {
        val rootNode = rootInActiveWindow ?: return false
        val nodes = rootNode.findAccessibilityNodeInfosByText(text)
        if (!nodes.isNullOrEmpty()) {
            val targetNode = nodes[0]
            val clicked = targetNode.performAction(AccessibilityNodeInfo.ACTION_CLICK)
            Log.i(TAG, "Clicked node '$text': $clicked")
            return clicked
        }
        return false
    }
}
