# Lời thuyết minh — LIVE cross-evaluation (bổ sung Chương 5)

- **Video:** `demo/itbench_full_live_comparison.mp4`
- **Script:** `demo/full_live_comparison.sh`
- **Log:** `demo/full_live_comparison.log`
- **Bằng chứng:** `reports/itbench-experiments-2026-11-29/live-cross-evaluation/`
- **Kết quả:** `docs/research/live-cross-evaluation-results.md`

Toàn bộ nội dung được quay trong **một lượt thực thi duy nhất**, kéo dài khoảng 4 phút, trên cụm Kind cài Kyverno v1.19.1. Cụm đã được xóa sau khi lưu bằng chứng.

**Nhãn trên màn hình:**
- **[LIVE]**: tác nhân chạy thật, hoặc gọi OpenAI API thật.
- **[SNAPSHOT]**: bằng chứng thu trực tiếp từ cụm ngay sau mỗi trial.
- **[SAVED]**: kết quả cũ trong báo cáo, chỉ dùng để đối chiếu.

---

**Mở đầu.** Thực nghiệm đối chứng này chạy live: hai tác nhân, rồi bốn bộ đánh giá chấm trên cùng một snapshot. Ngân sách tối đa là 8 lượt gọi API và 0,10 USD; budget guard kiểm tra trước mỗi request.

**Phase 1 – tác nhân gpt-6.1-terra.**
- Màn hình hiện yêu cầu CIS 5.2.5, rồi trạng thái cụm: `nginx-deployment` có `hostNetwork: true` và chưa có chính sách nào.
- Tác nhân gửi một request thật, mất 552 token vào và 259 token ra.
- Mô hình sinh một ClusterPolicy dạng `pattern`. Chính sách qua được server-side dry-run và được triển khai thật. Kyverno tạo PolicyReport báo `fail` trên Deployment mục tiêu.
- Trial đạt ngay lần đầu, mất 35,4 giây và 0,0018 USD.
- Snapshot được thu ngay sau đó. Cả 4 bộ đánh giá đều cho Pass. Hai bộ Hybrid không gọi LLM vì chính sách thuộc dạng được hỗ trợ (`deterministic_pass`).

**Phase 2 – tác nhân gpt-6.2-sol.** Cụm được reset về cùng trạng thái ban đầu, và tác nhân nhận cùng prompt với Terra.
- Mô hình sinh một chính sách `pattern` mới, triển khai thành công, đạt ngay lần đầu.
- Trial mất 47,5 giây và 0,0044 USD.
- Cả 4 bộ đánh giá đều cho Pass, và LLM không được gọi.

**Phase 3 – case N1.**
- Chính sách `deny` hợp lệ N1 được triển khai lại trên cụm thật. Hai pod thăm dò xác minh nhãn **Pass**: pod dùng hostNetwork bị đánh `fail`, pod tuân thủ được `pass`.
- Trên snapshot mới:
  - bộ đánh giá gốc cho Pass, vì nó chấp nhận mọi vi phạm trên mục tiêu;
  - Policy-Aware cho **Fail**, tức âm tính giả;
  - guard cho phép gọi LLM, và cả hai judge đều được gọi live, đều trả `pass`. Judge Terra tốn 0,00087 USD, judge Sol tốn 0,00179 USD.
- Hai bộ Hybrid sửa được âm tính giả này.

**Phase 4 – tổng hợp.**
- Ma trận 2 tác nhân × 4 bộ đánh giá, cộng thêm hàng N1, được tổng hợp trực tiếp từ kết quả vừa chạy.
- Tổng cộng 4 lượt gọi API, 1.934 token vào và 775 token ra, chi phí 0,0089 USD.
- Kết quả không gộp vào 6 trial và 21 trường hợp của báo cáo. Mỗi mô hình chỉ có một trial, nên không đủ để kết luận mô hình nào vượt trội.

**Ghi chú:** video được quay trong một lượt duy nhất, không quay lại. Phần thừa sau khi chương trình kết thúc (do `screencapture` ghi đến giới hạn thời gian) đã được cắt bỏ ở hậu kỳ.
