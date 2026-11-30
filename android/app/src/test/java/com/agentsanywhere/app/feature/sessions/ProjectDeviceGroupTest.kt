package com.agentsanywhere.app.feature.sessions

import com.agentsanywhere.app.model.AgentDevice
import com.agentsanywhere.app.model.AgentProject
import org.junit.Assert.assertEquals
import org.junit.Test

class ProjectDeviceGroupTest {
    private fun project(id: String, device: String) = AgentProject(
        id = id,
        userId = "user",
        connectorId = device,
        name = id,
        workspacePath = "/workspace",
        pinned = false,
        pinnedAt = null,
        activeSessionCount = 1,
        lastActivityAt = null,
        createdAt = "",
        updatedAt = "",
    )

    private fun device(id: String, name: String) = AgentDevice(id = id, name = name, online = true)

    @Test
    fun groupsFollowDeviceOrderAndKeepProjectOrderInsideGroup() {
        val projects = listOf(
            project("mac-1", "mac"),
            project("cloud-1", "cloud"),
            project("mac-2", "mac"),
        )
        val devices = listOf(device("cloud", "云电脑"), device("mac", "MacBook Pro (Aiden)"))

        val groups = groupProjectsByDevice(projects, devices)

        assertEquals(listOf("cloud", "mac"), groups.map { it.connectorId })
        assertEquals(listOf("云电脑", "MacBook Pro (Aiden)"), groups.map { it.deviceName })
        assertEquals(listOf("mac-1", "mac-2"), groups[1].projects.map { it.id })
        assertEquals(listOf("cloud-1"), groups[0].projects.map { it.id })
    }

    @Test
    fun unknownDeviceFallsBackToConnectorIdAndBlankNameFallsBackToo() {
        val projects = listOf(project("ghost", "missing"), project("mac-1", "mac"))
        val devices = listOf(device("mac", "   "))

        val groups = groupProjectsByDevice(projects, devices)

        assertEquals(listOf("mac", "missing"), groups.map { it.connectorId })
        assertEquals(listOf("mac", "missing"), groups.map { it.deviceName })
    }

    @Test
    fun emptyProjectsProduceNoGroupsAndDevicesWithoutProjectsAreSkipped() {
        val devices = listOf(device("cloud", "云电脑"), device("mac", "MacBook"))

        assertEquals(emptyList<ProjectDeviceGroup>(), groupProjectsByDevice(emptyList(), devices))
        assertEquals(
            listOf("mac"),
            groupProjectsByDevice(listOf(project("mac-1", "mac")), devices).map { it.connectorId },
        )
    }
}