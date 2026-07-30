package com.max.domain.model;

import jakarta.persistence.Entity;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

@Entity
@Table(name = "max_connected_devices")
@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class ConnectedDeviceEntity {

    @Id
    private String deviceId;
    private String deviceName;
    private String deviceType; // WINDOWS_DESKTOP, ANDROID_PHONE, IPAD, etc.
    private String ipAddress;
    private Boolean isOnline;
    private Integer batteryPercentage;
    private Long lastSeenTimestamp;
    private String osVersion;
}
