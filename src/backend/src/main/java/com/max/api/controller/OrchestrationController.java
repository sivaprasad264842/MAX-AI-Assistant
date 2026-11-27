package com.max.api.controller;

import com.max.application.service.OrchestrationService;
import com.max.domain.model.ConnectedDeviceEntity;
import com.max.domain.model.ExecutionPlanDto;
import com.max.domain.model.MemoryEntity;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.util.HashMap;
import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/api/v1/orchestrator")
@CrossOrigin(origins = "*")
public class OrchestrationController {

    private final OrchestrationService orchestrationService;

    public OrchestrationController(OrchestrationService orchestrationService) {
        this.orchestrationService = orchestrationService;
    }

    @GetMapping("/status")
    public ResponseEntity<Map<String, Object>> getSystemStatus() {
        Map<String, Object> status = new HashMap<>();
        status.put("service", "MAX Core Gateway");
        status.put("version", "1.0.0");
        status.put("status", "HEALTHY");
        status.put("uptime_seconds", 3600);
        return ResponseEntity.ok(status);
    }

    @PostMapping("/plan")
    public ResponseEntity<ExecutionPlanDto> parseCommandPlan(@RequestBody Map<String, String> request) {
        String command = request.getOrDefault("command", "");
        ExecutionPlanDto plan = orchestrationService.parseCommandToPlan(command);
        return ResponseEntity.ok(plan);
    }

    @GetMapping("/devices")
    public ResponseEntity<List<ConnectedDeviceEntity>> getDevices() {
        return ResponseEntity.ok(orchestrationService.getAllConnectedDevices());
    }

    @PostMapping("/memory")
    public ResponseEntity<MemoryEntity> storeMemory(@RequestBody Map<String, String> request) {
        String content = request.get("content");
        String category = request.getOrDefault("category", "LONG_TERM");
        String tags = request.getOrDefault("tags", "user_preference");
        return ResponseEntity.ok(orchestrationService.storeMemory(content, category, tags));
    }

    @GetMapping("/memory/search")
    public ResponseEntity<List<MemoryEntity>> searchMemory(@RequestParam("q") String query) {
        return ResponseEntity.ok(orchestrationService.searchMemories(query));
    }
}
