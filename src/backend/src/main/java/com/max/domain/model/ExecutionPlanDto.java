package com.max.domain.model;

import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.util.List;

@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class ExecutionPlanDto {
    private String planId;
    private String rawVoiceCommand;
    private List<TaskStepDto> steps;
    private boolean requiresUserConfirmation;
    private String overallStatus; // PENDING, EXECUTING, COMPLETED, FAILED

    @Data
    @Builder
    @NoArgsConstructor
    @AllArgsConstructor
    public static class TaskStepDto {
        private int stepNumber;
        private String targetSystem; // Windows, Android, Browser, Git
        private String actionName;
        private String parametersJson;
        private boolean requiresUserConfirmation;
        private String status;
        private String resultOutput;
    }
}
