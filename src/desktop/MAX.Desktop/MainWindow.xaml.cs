using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Input;
using MAX.Desktop.ViewModels;

namespace MAX.Desktop
{
    public partial class MainWindow : Window
    {
        public MainViewModel ViewModel { get; }

        public MainWindow()
        {
            this.InitializeComponent();
            ViewModel = new MainViewModel();
            if (this.Content is FrameworkElement frameworkElement)
            {
                frameworkElement.DataContext = ViewModel;
            }
        }

        private void SendButton_Click(object sender, RoutedEventArgs e)
        {
            SubmitPrompt();
        }

        private void PromptInput_KeyDown(object sender, KeyRoutedEventArgs e)
        {
            if (e.Key == Windows.System.VirtualKey.Enter)
            {
                SubmitPrompt();
            }
        }

        private void SubmitPrompt()
        {
            string text = PromptInput.Text.Trim();
            if (!string.IsNullOrEmpty(text))
            {
                ViewModel.SendUserPrompt(text);
                PromptInput.Text = string.Empty;
            }
        }
    }
}
