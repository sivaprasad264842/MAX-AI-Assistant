package com.max.domain.repository;

import com.max.domain.model.MemoryEntity;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.stereotype.Repository;

import java.util.List;

@Repository
public interface MemoryRepository extends JpaRepository<MemoryEntity, String> {
    List<MemoryEntity> findByCategory(String category);
    List<MemoryEntity> findByContentContainingIgnoreCase(String keyword);
}
