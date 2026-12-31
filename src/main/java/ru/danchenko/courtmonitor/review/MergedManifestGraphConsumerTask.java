package ru.danchenko.courtmonitor.review;

import org.gradle.api.DefaultTask;
import org.gradle.api.GradleException;
import org.gradle.api.file.RegularFileProperty;
import org.gradle.api.tasks.InputFile;
import org.gradle.api.tasks.PathSensitive;
import org.gradle.api.tasks.PathSensitivity;
import org.gradle.api.tasks.TaskAction;

public abstract class MergedManifestGraphConsumerTask extends DefaultTask {
    @InputFile
    @PathSensitive(PathSensitivity.NONE)
    public abstract RegularFileProperty getMergedManifest();

    // Deliberately not a verifier implementation: graph commissioning only.
    @TaskAction
    public final void rejectExecution() {
        throw new GradleException("HOLD_MANIFEST_GRAPH_TASK_EXECUTION_FORBIDDEN");
    }
}
