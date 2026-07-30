package com.max.domain.model;

import jakarta.persistence.Entity;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.time.Instant;

@Entity
@Table(name = "max_memories")
@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class MemoryEntity {

    @Id
    private String id;
    private String content;
    private String category; // SHORT_TERM, LONG_TERM, WORKING, SEMANTIC, TASK
    private String tags;
    private Long createdTimestamp;
    private Long lastAccessedTimestamp;
    private Float relevanceScore;

    public static MemoryEntity createNew(String content, String category, String tags) {
        long now = Instant.now().getEpochSecond();
        return MemoryEntity.builder()
                .id(java.util.UUID.randomUUID().toString())
                .content(content)
                .category(category)
                .tags(tags)
                .createdTimestamp(now)
                .lastAccessedTimestamp(now)
                .relevanceScore(1.0f)
                .build();
    }
}
