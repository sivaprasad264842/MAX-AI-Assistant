package com.max.domain.repository;

import com.max.domain.model.ConnectedDeviceEntity;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.stereotype.Repository;

import java.util.List;

@Repository
public interface ConnectedDeviceRepository extends JpaRepository<ConnectedDeviceEntity, String> {
    List<ConnectedDeviceEntity> findByIsOnlineTrue();
}
