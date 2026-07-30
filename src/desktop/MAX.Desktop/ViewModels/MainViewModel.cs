using System;
using System.Collections.ObjectModel;
using System.Threading.Tasks;
using Microsoft.UI.Dispatching;

namespace MAX.Desktop.ViewModels
{
    public class TaskStepModel
    {
        public int StepNumber { get; set; }
        public string TargetSystem { get; set; } = string.Empty;
        public string ActionName { get; set; } = string.Empty;
        public string Status { get; set; } = "PENDING";
        public bool RequiresUserConfirmation { get; set; }
    }

    public class ConnectedDeviceModel
    {
        public string DeviceName { get; set; } = string.Empty;
        public string DeviceType { get; set; } = string.Empty;
        public string IpAddress { get; set; } = string.Empty;
        public bool IsOnline { get; set; }
        public int BatteryPercentage { get; set; }
        public string BatteryText => $"{BatteryPercentage}%";
    }

    public class ConversationMessage
    {
        public string Sender { get; set; } = string.Empty; // "USER" or "MAX"
        public string Text { get; set; } = string.Empty;
        public string Timestamp { get; set; } = DateTime.Now.ToString("HH:mm:ss");
        public string ModelUsed { get; set; } = string.Empty;
    }

    public class MainViewModel
    {
        private readonly DispatcherQueue? _dispatcherQueue;

        public ObservableCollection<ConversationMessage> Messages { get; set; } = new();
        public ObservableCollection<TaskStepModel> ExecutionSteps { get; set; } = new();
        public ObservableCollection<ConnectedDeviceModel> ConnectedDevices { get; set; } = new();

        public string ActiveModelName { get; set; } = "Qwen2.5-3B-Instruct (Fast Reply)";
        public float CpuUsage { get; set; } = 14.5f;
        public float GpuUsage { get; set; } = 38.2f;
        public float RamUsageGb { get; set; } = 8.4f;
        public float LatencyMs { get; set; } = 142.0f;
        public string ListeningStatus { get; set; } = "LISTENING ('Hey MAX')";

        public MainViewModel()
        {
            _dispatcherQueue = DispatcherQueue.GetForCurrentThread();
            LoadSampleData();
        }

        private void LoadSampleData()
        {
            Messages.Add(new ConversationMessage
            {
                Sender = "MAX",
                Text = "Good morning Siva. Systems operational. All local models loaded and devices connected.",
                ModelUsed = "Qwen2.5-3B-Instruct"
            });

            ConnectedDevices.Add(new ConnectedDeviceModel
            {
                DeviceName = "MAX Workstation (Windows 11)",
                DeviceType = "WINDOWS_DESKTOP",
                IpAddress = "127.0.0.1",
                IsOnline = true,
                BatteryPercentage = 100
            });

            ConnectedDevices.Add(new ConnectedDeviceModel
            {
                DeviceName = "Siva's Galaxy S24 Ultra",
                DeviceType = "ANDROID_PHONE",
                IpAddress = "192.168.1.105",
                IsOnline = true,
                BatteryPercentage = 88
            });

            ConnectedDevices.Add(new ConnectedDeviceModel
            {
                DeviceName = "Siva's iPad Pro",
                DeviceType = "IPAD",
                IpAddress = "192.168.1.112",
                IsOnline = true,
                BatteryPercentage = 94
            });

            ExecutionSteps.Add(new TaskStepModel
            {
                StepNumber = 1,
                TargetSystem = "Android",
                ActionName = "Launch Instagram",
                Status = "COMPLETED",
                RequiresUserConfirmation = false
            });
            ExecutionSteps.Add(new TaskStepModel
            {
                StepNumber = 2,
                TargetSystem = "Android",
                ActionName = "Find contact 'Siva'",
                Status = "COMPLETED",
                RequiresUserConfirmation = false
            });
            ExecutionSteps.Add(new TaskStepModel
            {
                StepNumber = 3,
                TargetSystem = "Android",
                ActionName = "Send message: 'Hi'",
                Status = "AWAITING CONFIRMATION",
                RequiresUserConfirmation = true
            });
        }

        public void SendUserPrompt(string text)
        {
            if (string.IsNullOrWhiteSpace(text)) return;

            Messages.Add(new ConversationMessage
            {
                Sender = "USER",
                Text = text
            });

            Task.Run(async () =>
            {
                await Task.Delay(250);
                if (_dispatcherQueue != null)
                {
                    _dispatcherQueue.TryEnqueue(() =>
                    {
                        Messages.Add(new ConversationMessage
                        {
                            Sender = "MAX",
                            Text = $"Processing your command: '{text}'. Executing local pipeline.",
                            ModelUsed = "Qwen2.5-3B-Instruct"
                        });
                    });
                }
            });
        }
    }
}
