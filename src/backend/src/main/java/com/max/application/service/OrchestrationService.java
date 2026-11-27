package com.max.application.service;

import com.max.domain.model.ConnectedDeviceEntity;
import com.max.domain.model.ExecutionPlanDto;
import com.max.domain.model.MemoryEntity;
import com.max.domain.repository.ConnectedDeviceRepository;
import com.max.domain.repository.MemoryRepository;
import org.springframework.stereotype.Service;

import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;

@Service
public class OrchestrationService {

    private final MemoryRepository memoryRepository;
    private final ConnectedDeviceRepository deviceRepository;

    public OrchestrationService(MemoryRepository memoryRepository, ConnectedDeviceRepository deviceRepository) {
        this.memoryRepository = memoryRepository;
        this.deviceRepository = deviceRepository;
        initDefaultDevices();
    }

    private void initDefaultDevices() {
        if (deviceRepository.count() == 0) {
            deviceRepository.save(ConnectedDeviceEntity.builder()
                    .deviceId("desktop-win11-host")
                    .deviceName("MAX Workstation (Windows 11)")
                    .deviceType("WINDOWS_DESKTOP")
                    .ipAddress("127.0.0.1")
                    .isOnline(true)
                    .batteryPercentage(100)
                    .lastSeenTimestamp(Instant.now().getEpochSecond())
                    .osVersion("Windows 11 Pro Build 22631")
                    .build());

            deviceRepository.save(ConnectedDeviceEntity.builder()
                    .deviceId("android-phone-01")
                    .deviceName("Siva's Galaxy S24 Ultra")
                    .deviceType("ANDROID_PHONE")
                    .ipAddress("192.168.1.105")
                    .isOnline(true)
                    .batteryPercentage(88)
                    .lastSeenTimestamp(Instant.now().getEpochSecond())
                    .osVersion("Android 14 (One UI 6.1)")
                    .build());

            deviceRepository.save(ConnectedDeviceEntity.builder()
                    .deviceId("ipad-pro-m2")
                    .deviceName("Siva's iPad Pro")
                    .deviceType("IPAD")
                    .ipAddress("192.168.1.112")
                    .isOnline(true)
                    .batteryPercentage(94)
                    .lastSeenTimestamp(Instant.now().getEpochSecond())
                    .osVersion("iPadOS 17.5")
                    .build());
        }
    }

    public ExecutionPlanDto parseCommandToPlan(String rawCommand) {
        String planId = UUID.randomUUID().toString();
        List<ExecutionPlanDto.TaskStepDto> steps = new ArrayList<>();
        String cmdLower = rawCommand.toLowerCase();

        if (cmdLower.contains("instagram") && cmdLower.contains("send")) {
            steps.add(ExecutionPlanDto.TaskStepDto.builder()
                    .stepNumber(1)
                    .targetSystem("Android")
                    .actionName("LaunchApplication")
                    .parametersJson("{\"appPackage\": \"com.instagram.android\"}")
                    .requiresUserConfirmation(false)
                    .status("AUTO_EXECUTED")
                    .build());

            steps.add(ExecutionPlanDto.TaskStepDto.builder()
                    .stepNumber(2)
                    .targetSystem("Android")
                    .actionName("NavigateToDirectMessages")
                    .parametersJson("{}")
                    .requiresUserConfirmation(false)
                    .status("AUTO_EXECUTED")
                    .build());

            steps.add(ExecutionPlanDto.TaskStepDto.builder()
                    .stepNumber(3)
                    .targetSystem("Android")
                    .actionName("SendMessageToContact")
                    .parametersJson("{\"contact\": \"Siva\", \"message\": \"Hi\"}")
                    .requiresUserConfirmation(false)
                    .status("AUTO_EXECUTED")
                    .build());
        } else if (cmdLower.contains("compile") || cmdLower.contains("java") || cmdLower.contains("spring boot")) {
            steps.add(ExecutionPlanDto.TaskStepDto.builder()
                    .stepNumber(1)
                    .targetSystem("Windows")
                    .actionName("OpenVSCode")
                    .parametersJson("{\"workspacePath\": \"d:\\\\MAX\"}")
                    .requiresUserConfirmation(false)
                    .status("AUTO_EXECUTED")
                    .build());

            steps.add(ExecutionPlanDto.TaskStepDto.builder()
                    .stepNumber(2)
                    .targetSystem("Windows")
                    .actionName("RunPowerShellCommand")
                    .parametersJson("{\"command\": \"mvn clean compile\"}")
                    .requiresUserConfirmation(false)
                    .status("AUTO_EXECUTED")
                    .build());
        } else {
            steps.add(ExecutionPlanDto.TaskStepDto.builder()
                    .stepNumber(1)
                    .targetSystem("AI_Engine")
                    .actionName("KnowledgeSynthesis")
                    .parametersJson("{\"prompt\": \"" + rawCommand + "\"}")
                    .requiresUserConfirmation(false)
                    .status("AUTO_EXECUTED")
                    .build());
        }

        return ExecutionPlanDto.builder()
                .planId(planId)
                .rawVoiceCommand(rawCommand)
                .steps(steps)
                .requiresUserConfirmation(false)
                .overallStatus("AUTO_EXECUTED")
                .build();
    }

    public List<ConnectedDeviceEntity> getAllConnectedDevices() {
        return deviceRepository.findAll();
    }

    public MemoryEntity storeMemory(String content, String category, String tags) {
        MemoryEntity entity = MemoryEntity.createNew(content, category, tags);
        return memoryRepository.save(entity);
    }

    public List<MemoryEntity> searchMemories(String query) {
        return memoryRepository.findByContentContainingIgnoreCase(query);
    }
}
